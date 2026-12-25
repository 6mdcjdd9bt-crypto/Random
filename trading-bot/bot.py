#!/usr/bin/env python3
"""Paper-Trading-Bot: kauft kurze Rücksetzer im Aufwärtstrend. Anleitung: README.md"""
import csv
import datetime as dt
import http.client
import io
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

SYMBOL = "SPY"
POSITION = 0.95      # höchstens dieser Anteil des Kontos wird investiert
STOP_LOSS = 0.08     # Stop beim Broker, so weit unter dem Kaufkurs
DAY_LOSS = 0.03      # ab diesem Tagesverlust des Kontos wird alles verkauft
COST = 0.0002        # Backtest: angenommene Kosten je Kauf bzw. Verkauf
POLL = 15            # Sekunden zwischen zwei Live-Abfragen

# Bewusst fest auf das Spielgeld-Konto eingestellt.
TRADE_URL = "https://paper-api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets"
LEAN_URL = "https://raw.githubusercontent.com/QuantConnect/Lean/master/Data/equity/usa"

HERE = Path(__file__).resolve().parent
STOP_FILE = HERE / "STOP"
log = logging.getLogger("bot")


# ---------- Strategie (identisch für Backtest und Live) ----------

def want_position(closes, price, holding):
    """closes: Schlusskurse bis gestern, price: aktueller Kurs. True = investiert sein."""
    c = [*closes[-199:], price]
    if len(c) < 200:
        return False
    if holding:
        return price <= sum(c[-5:]) / 5          # halten, bis der Kurs sich erholt hat
    moves = [c[-2] - c[-3], c[-1] - c[-2]]
    up = sum(m for m in moves if m > 0)
    down = -sum(m for m in moves if m < 0)
    dip = down > 0 and up / (up + down) < 0.10   # RSI(2) unter 10
    return dip and price > sum(c) / 200


# ---------- Backtest ----------

def backtest(days, cash=100_000.0, cost=COST):
    """days: (datum, eröffnung, tief_vor_entscheidung, entscheidungskurs, tief_danach, schluss)"""
    closes, curve, trades = [], [], []
    qty = stop = bought = 0
    equity = start = cash

    def sell(date, price, why):
        nonlocal cash, qty
        price *= 1 - cost
        cash += qty * price
        trades.append((*bought, date, price, qty * (price - bought[1]), why))
        qty = 0

    for date, open_, low1, price, low2, close in days:
        acted = False
        if qty:
            level = max(stop, closes[-1] - DAY_LOSS * equity / qty)
            if low1 <= level:
                sell(date, min(open_, level), "Stop")
                acted = True
        if not acted:
            want = want_position(closes, price, qty > 0)
            if qty and not want:
                sell(date, price, "Signal")
            elif want and not qty:
                qty = int(cash * POSITION / price)
                bought = (date, price * (1 + cost))
                cash -= qty * bought[1]
                stop = price * (1 - STOP_LOSS)
                level = max(stop, price - DAY_LOSS * equity / qty) if qty else 0
        if qty and low2 <= level:
            sell(date, min(price, level), "Stop")
        equity = cash + qty * close
        closes.append(close)
        curve.append((date, equity))
    # Vergleich erst ab dem Tag, an dem die Strategie überhaupt handeln kann.
    base = closes[199]
    return curve[199:], [(d, start * c / base) for (d, _), c in zip(curve[199:], closes[199:])], trades


def stats(curve):
    v = [x for _, x in curve]
    r = [b / a - 1 for a, b in zip(v, v[1:])]
    years = (dt.date.fromisoformat(curve[-1][0]) - dt.date.fromisoformat(curve[0][0])).days / 365.25
    peak, dd = v[0], 0.0
    for x in v:
        peak = max(peak, x)
        dd = max(dd, 1 - x / peak)
    mean = sum(r) / len(r) if r else 0
    sd = (sum((x - mean) ** 2 for x in r) / len(r)) ** 0.5 if r else 0
    return {"total": v[-1] / v[0] - 1, "dd": dd, "sharpe": mean / sd * 252 ** 0.5 if sd else 0,
            "cagr": (v[-1] / v[0]) ** (1 / years) - 1 if years > 0 else 0}


def lean_days():
    """Echte SPY-Stundenkurse 1998 bis März 2021, ohne Anmeldung."""
    cache = HERE / "data"
    cache.mkdir(exist_ok=True)

    def get(path):
        f = cache / path.replace("/", "_")
        if not f.exists():
            with urllib.request.urlopen(f"{LEAN_URL}/{path}", timeout=60) as r:
                f.write_bytes(r.read())
        return f.read_bytes()

    factors = [(r[0], float(r[1]) * float(r[2]))
               for r in csv.reader(io.StringIO(get(f"factor_files/{SYMBOL.lower()}.csv").decode()))]
    z = zipfile.ZipFile(io.BytesIO(get(f"hour/{SYMBOL.lower()}.zip")))
    by_day = {}
    for line in z.read(z.namelist()[0]).decode().splitlines():
        t, o, h, lo, c, _ = line.split(",")
        o, lo, c = int(o), int(lo), int(c)
        # Vor 2008 enthält die Datei falsche Tiefstkurse (z. B. 27.10.2005: 119 -> 109 -> 119 in einer Stunde).
        # Spätere Ausschläge bleiben drin, sie waren echt (Finanzkrise 2008, Flash Crash 2010).
        if t < "2008" and lo < min(o, c) * 0.97:
            lo = min(o, c)
        by_day.setdefault(t[:8], []).append((o, lo, c))
    days = []
    for d, bars in by_day.items():
        if len(bars) < 2:
            continue
        f = next((f for until, f in factors if d <= until), 1) / 10_000   # Dividenden einrechnen
        days.append((f"{d[:4]}-{d[4:6]}-{d[6:]}", bars[0][0] * f, min(b[1] for b in bars[:-1]) * f,
                     bars[-1][0] * f, bars[-1][1] * f, bars[-1][2] * f))
    return days


def alpaca_days():
    """Kurse von 2016 bis gestern über das eigene Alpaca-Konto."""
    from zoneinfo import ZoneInfo
    end = dt.date.today() - dt.timedelta(days=1)
    closing = {c["date"]: int(c["close"][:2])
               for c in api("GET", f"/v2/calendar?start=2016-01-01&end={end}")}
    hours = {}
    for b in bars("1Hour", "2016-01-01", end, "sip"):
        t = dt.datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
        hours.setdefault(t.date().isoformat(), {})[t.hour] = b
    days = []
    for b in bars("1Day", "2016-01-01", end, "sip"):
        d = b["t"][:10]
        last = hours.get(d, {}).get(closing.get(d, 0) - 1)
        if last:
            # Tagestief gilt vor wie nach der Entscheidung: im Zweifel zu Ungunsten der Strategie.
            days.append((d, b["o"], b["l"], last["o"], last["l"], b["c"]))
    return days


# ---------- Alpaca ----------

def api(method, path, body=None, base=None):
    req = urllib.request.Request(
        (base or TRADE_URL) + path, method=method, data=json.dumps(body).encode() if body else None,
        headers={"APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"],
                 "APCA-API-SECRET-KEY": os.environ["APCA_API_SECRET_KEY"],
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def bars(timeframe, start, end, feed):
    out, token = [], None
    while True:
        q = {"timeframe": timeframe, "start": start, "end": end, "adjustment": "all", "feed": feed, "limit": 10000}
        if token:
            q["page_token"] = token
        page = api("GET", f"/v2/stocks/{SYMBOL}/bars?{urllib.parse.urlencode(q)}", base=DATA_URL)
        out += page.get("bars") or []
        token = page.get("next_page_token")
        if not token:
            return out


def position():
    try:
        return int(float(api("GET", f"/v2/positions/{SYMBOL}")["qty"]))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 0
        raise


def open_orders():
    return api("GET", f"/v2/orders?status=open&symbols={SYMBOL}")


def flatten(why):
    """Alle Orders löschen und die Position verkaufen. Darf beliebig oft aufgerufen werden."""
    orders = open_orders()
    if any(o["side"] == "sell" and o["type"] == "market" for o in orders):
        return                                      # Verkauf läuft schon
    for o in orders:
        api("DELETE", f"/v2/orders/{o['id']}")
    for _ in range(10):
        if not open_orders():
            break
        time.sleep(1)
    else:
        log.warning("Orders noch nicht gelöscht, neuer Versuch beim nächsten Durchlauf")
        return
    qty = position()                                # erst jetzt lesen: der Stop könnte gerade gegriffen haben
    if qty > 0:
        api("POST", "/v2/orders", {"symbol": SYMBOL, "qty": str(qty), "side": "sell",
                                   "type": "market", "time_in_force": "day"})
        log.info("VERKAUF %s x %s (%s)", qty, SYMBOL, why)


def tick():
    """Ein Durchlauf. Der Zustand kommt immer vom Broker, ein Neustart ist daher jederzeit unkritisch."""
    if STOP_FILE.exists():
        flatten("Not-Aus")
        return "Not-Aus aktiv (Datei STOP löschen, um weiterzumachen)"
    clock = api("GET", "/v2/clock")
    if not clock["is_open"]:
        return f"Börse geschlossen, öffnet {clock['next_open'][:16].replace('T', ' ')} (New York)"

    account = api("GET", "/v2/account")
    equity, last_equity = float(account["equity"]), float(account["last_equity"])
    price = float(api("GET", f"/v2/stocks/{SYMBOL}/trades/latest?feed=iex", base=DATA_URL)["trade"]["p"])
    qty = position()
    status = f"{SYMBOL} {price:.2f} | Bestand {qty} | Konto {equity:,.2f} $ ({equity / last_equity - 1:+.2%} heute)"

    if equity <= last_equity * (1 - DAY_LOSS):
        flatten("Tagesverlust-Grenze")
        return status + " | Tagesverlust-Grenze erreicht"

    now, close = (dt.datetime.fromisoformat(clock[k][:19]) for k in ("timestamp", "next_close"))
    today = now.date().isoformat()
    if not dt.timedelta(minutes=5) < close - now <= dt.timedelta(hours=1):
        return status + " | entscheidet 1 Std. vor Börsenschluss"

    # Höchstens eine Aktion pro Tag, wie im Backtest.
    if any(o["type"] == "market" for o in open_orders()):
        return status + " | Order läuft"
    done = api("GET", f"/v2/orders?status=closed&symbols={SYMBOL}&limit=50&direction=desc")
    if any((o["filled_at"] or "")[:10] == today for o in done):
        return status + " | heute schon gehandelt"

    history = [b for b in bars("1Day", now.date() - dt.timedelta(days=400), today, "iex") if b["t"][:10] < today]
    sessions = api("GET", f"/v2/calendar?start={now.date() - dt.timedelta(days=10)}&end={today}")
    yesterday = [s["date"] for s in sessions if s["date"] < today][-1]
    if len(history) < 199 or history[-1]["t"][:10] != yesterday:
        log.warning("Kurshistorie unvollständig, keine Entscheidung")
        return status

    want = want_position([b["c"] for b in history], price, qty > 0)
    if qty and not want:
        flatten("Signal")
    elif want and not qty:
        n = int(min(equity, float(account["cash"])) * POSITION / price)
        if n > 0:
            # Der Stop liegt beim Broker und wirkt auch, wenn dieser Rechner aus ist.
            # Die feste ID verhindert Doppelkäufe, falls eine Antwort verloren geht.
            api("POST", "/v2/orders", {
                "symbol": SYMBOL, "qty": str(n), "side": "buy", "type": "market", "time_in_force": "gtc",
                "order_class": "oto", "stop_loss": {"stop_price": f"{price * (1 - STOP_LOSS):.2f}"},
                "client_order_id": f"dip-{today}"})
            log.info("KAUF %s x %s bei ca. %.2f", n, SYMBOL, price)
    return status + " | Entscheidung: " + ("investiert" if want else "nicht investiert")


def run():
    log.info("Bot gestartet (Spielgeld). Beenden mit Strg+C, Not-Aus: Datei STOP anlegen.")
    next_report = 0
    while True:
        try:
            print(f"\r{dt.datetime.now():%H:%M:%S} {tick()}"[:160].ljust(160), end="", flush=True)
            if time.time() >= next_report:
                next_report = time.time() + 300
                dashboard()
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")[:300]
            if e.code in (401, 403) and "/orders" not in e.url:
                sys.exit(f"\nAlpaca lehnt die Zugangsdaten ab ({e.code}): {text}")
            log.error("Alpaca-Fehler %s bei %s: %s", e.code, e.url, text)
        except (OSError, http.client.HTTPException, ValueError, KeyError) as e:
            log.error("Fehler, neuer Versuch folgt: %r", e)
        time.sleep(POLL)


# ---------- Berichte ----------

def dashboard():
    h = api("GET", "/v2/account/portfolio/history?period=1A&timeframe=1D")
    curve = [(dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat(), e)
             for t, e in zip(h["timestamp"], h["equity"]) if e]
    if len(curve) < 2:
        return
    closes = {b["t"][:10]: b["c"] for b in bars("1Day", curve[0][0], dt.date.today(), "iex")}
    bench, last = [], next(iter(closes.values()), None)
    if last is None:
        return
    first = last
    for d, _ in curve:
        last = closes.get(d, last)
        bench.append((d, curve[0][1] * last / first))
    orders = api("GET", f"/v2/orders?status=closed&symbols={SYMBOL}&limit=500")
    rows = [(o["filled_at"][:10], "Kauf" if o["side"] == "buy" else "Verkauf", o["filled_qty"],
             f"{float(o['filled_avg_price']):.2f}") for o in orders if o["filled_at"]]
    write_report(HERE / "dashboard.html", "Paper-Trading live", curve, bench,
                 ("Datum", "Aktion", "Stück", "Kurs ($)"), rows, refresh=True)


def write_report(path, title, curve, bench, head, rows, refresh=False):
    data = {"title": title, "symbol": SYMBOL, "dates": [d for d, _ in curve],
            "bot": [round(v, 2) for _, v in curve], "hold": [round(v, 2) for _, v in bench],
            "stats": [stats(curve), stats(bench)], "head": head, "rows": rows, "refresh": refresh}
    page = (HERE / "report.html").read_text(encoding="utf-8")
    path.write_text(page.replace("/*DATA*/null", json.dumps(data).replace("<", "\\u003c")), encoding="utf-8")


def run_backtest(days):
    curve, bench, trades = backtest(days)
    print(f"{SYMBOL} {curve[0][0]} bis {curve[-1][0]}, Kosten {COST:.2%} je Order\n")
    print(f"{'':22}{'pro Jahr':>10}{'gesamt':>10}{'größter Verlust':>18}{'Sharpe':>8}")
    for name, c in (("Bot", curve), ("Kaufen und Halten", bench)):
        s = stats(c)
        print(f"{name:22}{s['cagr']:>10.1%}{s['total']:>10.0%}{s['dd']:>18.1%}{s['sharpe']:>8.2f}")
    if trades:
        print(f"\n{len(trades)} Trades, {sum(t[4] > 0 for t in trades) / len(trades):.0%} mit Gewinn, "
              f"{sum(t[5] == 'Stop' for t in trades)} durch Stop beendet")
    rows = [(b, f"{bp:.2f}", s, f"{sp:.2f}", f"{g:,.0f}", why) for b, bp, s, sp, g, why in reversed(trades)]
    write_report(HERE / "backtest.html", "Backtest", curve, bench,
                 ("Kauf", "Kurs ($)", "Verkauf", "Kurs ($)", "Ergebnis ($)", "Grund"), rows)
    print(f"Bericht: {HERE / 'backtest.html'}")


def main():
    cmd = sys.argv[1:]
    if cmd not in (["backtest"], ["backtest", "--alpaca"], ["run"]):
        sys.exit("Aufruf: python bot.py backtest [--alpaca] | run")
    logging.basicConfig(level=logging.INFO, format="\n%(asctime)s %(message)s", handlers=[
        logging.StreamHandler(), logging.FileHandler(HERE / "bot.log", encoding="utf-8")])
    if cmd != ["backtest"] and not (os.environ.get("APCA_API_KEY_ID") and os.environ.get("APCA_API_SECRET_KEY")):
        sys.exit("Bitte APCA_API_KEY_ID und APCA_API_SECRET_KEY setzen, siehe README.md")
    if cmd == ["run"]:
        try:
            run()
        except KeyboardInterrupt:
            print("\nBeendet. Eine offene Position bleibt mit Stop beim Broker bestehen.")
    else:
        run_backtest(alpaca_days() if "--alpaca" in cmd else lean_days())


if __name__ == "__main__":
    main()
