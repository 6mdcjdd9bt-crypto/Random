"""Start: python -m unittest   (braucht weder Internet noch Zugangsdaten)"""
import datetime as dt
import json
import os
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import bot

UP = [100 + i * 0.1 for i in range(199)]           # Aufwärtstrend, zuletzt 119,80
TODAY = "2026-03-10"


class Broker:
    """Simuliert die benutzten Alpaca-Endpunkte."""

    def __init__(self):
        self.now, self.close, self.is_open = f"{TODAY}T15:01:00", f"{TODAY}T16:00:00", True
        self.equity = self.last_equity = self.cash = 100_000.0
        self.price, self.qty, self.orders, self.posts = 117.0, 0, [], 0
        self.cancel_works = True
        days = [dt.date(2026, 3, 9) - dt.timedelta(days=i) for i in range(199)]
        self.bars = [{"t": f"{d}T04:00:00Z", "c": c} for d, c in zip(reversed(days), UP)]

    def add(self, **o):
        self.orders.append({"id": str(len(self.orders)), "status": "open", "filled_at": None, **o})

    def fill(self):
        for o in self.orders:
            if o["status"] == "open" and o["type"] == "market":
                o.update(status="filled", filled_at=f"{TODAY}T19:02:00Z", filled_qty=o["qty"], filled_avg_price=self.price)
                self.qty += int(o["qty"]) * (1 if o["side"] == "buy" else -1)
                if o.get("stop_loss"):
                    self.add(side="sell", type="stop", qty=o["qty"])

    def handle(self, method, path, q, body):
        if path == "/v2/clock":
            return 200, {"is_open": self.is_open, "timestamp": self.now + ".123456789-04:00",
                         "next_close": self.close + "-04:00", "next_open": "2026-03-11T09:30:00-04:00"}
        if path == "/v2/account":
            return 200, {"equity": str(self.equity), "last_equity": str(self.last_equity), "cash": str(self.cash)}
        if path == "/v2/account/portfolio/history":
            t = int(dt.datetime(2026, 3, 8, 12, tzinfo=dt.timezone.utc).timestamp())
            return 200, {"timestamp": [t - 86400, t, t + 86400], "equity": [0, 100000, 100500]}
        if path == "/v2/calendar":
            return 200, [{"date": "2026-03-09", "close": "16:00"}, {"date": TODAY, "close": "16:00"}]
        if path.endswith("/trades/latest"):
            return 200, {"trade": {"p": self.price}}
        if path.endswith("/bars"):                 # auf zwei Seiten verteilt
            return 200, ({"bars": self.bars[100:], "next_page_token": None} if "page_token" in q
                         else {"bars": self.bars[:100], "next_page_token": "x"})
        if path.startswith("/v2/positions/"):
            return (200, {"qty": str(self.qty)}) if self.qty else (404, {"message": "position does not exist"})
        if path == "/v2/orders" and method == "GET":
            return 200, [o for o in self.orders if (o["status"] == "open") == (q["status"] == ["open"])]
        if path == "/v2/orders" and method == "POST":
            if any(o.get("client_order_id") and o.get("client_order_id") == body.get("client_order_id") for o in self.orders):
                return 422, {"message": "client_order_id must be unique"}
            self.posts += 1
            self.add(**body)
            return 200, self.orders[-1]
        if method == "DELETE":
            if self.cancel_works:
                self.orders[int(path.split("/")[-1])]["status"] = "canceled"
            return 204, None
        return 404, {}


class LiveTest(unittest.TestCase):
    def setUp(self):
        broker = self.b = Broker()

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                assert self.headers["APCA-API-KEY-ID"] == "k" and self.headers["APCA-API-SECRET-KEY"] == "s"
                url = urllib.parse.urlparse(self.path)
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                code, out = broker.handle(self.command, url.path, urllib.parse.parse_qs(url.query), json.loads(raw or "{}"))
                self.send_response(code)
                self.end_headers()
                if out is not None:
                    self.wfile.write(json.dumps(out).encode())
            do_GET = do_POST = do_DELETE = answer

            def log_message(self, *a):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.saved = {k: getattr(bot, k) for k in ("TRADE_URL", "DATA_URL", "STOP_FILE")}
        self.addCleanup(lambda: [setattr(bot, k, v) for k, v in self.saved.items()])
        bot.TRADE_URL = bot.DATA_URL = f"http://127.0.0.1:{server.server_port}"
        bot.STOP_FILE = Path(tmp.name) / "STOP"
        os.environ.update(APCA_API_KEY_ID="k", APCA_API_SECRET_KEY="s", no_proxy="127.0.0.1")
        self.addCleanup(setattr, bot.time, "sleep", bot.time.sleep)
        bot.time.sleep = lambda s: None
        bot.log.disabled = True

    def hold(self):
        self.b.qty, self.b.cash = 800, 6_400.0
        self.b.add(side="sell", type="stop", qty="800")

    def sells(self):
        return [o for o in self.b.orders if o["side"] == "sell" and o["type"] == "market"]

    def test_buys_dip_once_with_stop(self):
        bot.tick()
        bot.tick()                                 # Order noch offen
        self.b.fill()
        bot.tick()                                 # schon gekauft
        self.assertEqual(self.b.posts, 1)
        o = self.b.orders[0]
        self.assertEqual((o["side"], o["qty"]), ("buy", str(int(95_000 / 117))))
        self.assertEqual(o["stop_loss"]["stop_price"], "107.64")

    def test_no_buy_without_dip_or_outside_window(self):
        self.b.price = 120.0
        bot.tick()
        self.b.price = 117.0
        for now in ("10:00:00", "14:59:00", "15:56:00"):
            self.b.now = f"{TODAY}T{now}"
            bot.tick()
        self.b.is_open = False
        bot.tick()
        self.assertEqual(self.b.posts, 0)

    def test_no_buy_with_stale_history(self):
        self.b.bars[-1]["t"] = "2026-03-08T04:00:00Z"
        bot.tick()
        self.assertEqual(self.b.posts, 0)

    def test_no_buy_on_day_a_stop_filled(self):
        self.b.add(side="sell", type="stop", qty="800")
        self.b.orders[0].update(status="filled", filled_at=f"{TODAY}T15:00:00Z")
        bot.tick()
        self.assertEqual(self.b.posts, 0)

    def test_exit_after_recovery_cancels_stop_first(self):
        self.hold()
        self.b.price = 121.0
        bot.tick()
        bot.tick()
        self.assertEqual(self.b.orders[0]["status"], "canceled")
        self.assertEqual([o["qty"] for o in self.sells()], ["800"])

    def test_holds_while_dip_lasts(self):
        self.hold()
        bot.tick()
        self.assertEqual(self.b.posts, 0)

    def test_day_loss_sells_at_any_time_and_blocks_buying(self):
        self.hold()
        self.b.now, self.b.equity = f"{TODAY}T10:00:00", 96_900.0
        bot.tick()
        bot.tick()
        self.b.fill()
        self.b.now = f"{TODAY}T15:01:00"
        bot.tick()
        self.assertEqual((self.b.posts, self.b.qty), (1, 0))

    def test_kill_switch_sells_and_cancels_pending_buy(self):
        self.hold()
        self.b.add(side="buy", type="market", qty="5")
        bot.STOP_FILE.touch()
        bot.tick()
        bot.tick()
        self.assertEqual(self.b.orders[1]["status"], "canceled")
        self.assertEqual(len(self.sells()), 1)

    def test_never_sells_while_cancel_is_pending(self):
        self.hold()
        self.b.cancel_works = False
        bot.STOP_FILE.touch()
        bot.tick()
        self.assertEqual(self.sells(), [])

    def test_dashboard(self):
        bot.tick()
        self.b.fill()
        saved, bot.HERE = bot.HERE, bot.STOP_FILE.parent
        self.addCleanup(setattr, bot, "HERE", saved)
        (bot.HERE / "report.html").write_text((saved / "report.html").read_text(encoding="utf-8"), encoding="utf-8")
        bot.dashboard()
        self.assertIn('"bot": [100000, 100500]', (bot.HERE / "dashboard.html").read_text(encoding="utf-8"))


class BacktestTest(unittest.TestCase):
    def run_days(self, *extra):
        days = [(f"2025-{1 + i // 28:02}-{1 + i % 28:02}", c, c, c, c, c) for i, c in enumerate(UP)]
        return bot.backtest(days + list(extra), cost=0)

    def test_buy_and_signal_exit(self):
        curve, _, trades = self.run_days(("2025-12-01", 117, 117, 117, 117, 117), ("2025-12-02", 121, 121, 121, 121, 121))
        qty = int(95_000 / 117)
        self.assertEqual(trades, [("2025-12-01", 117, "2025-12-02", 121, qty * 4, "Signal")])
        self.assertAlmostEqual(curve[-1][1], 100_000 + qty * 4)

    def test_gap_below_stop_fills_at_open_not_at_stop(self):
        _, _, trades = self.run_days(("2025-12-01", 117, 117, 117, 117, 117), ("2025-12-02", 100, 99, 101, 101, 101))
        self.assertEqual(trades[0][3:], (100, int(95_000 / 117) * -17, "Stop"))

    def test_day_loss_limit(self):
        curve, _, _ = self.run_days(("2025-12-01", 117, 117, 117, 117, 117), ("2025-12-02", 117, 110, 111, 111, 111))
        self.assertAlmostEqual(curve[-1][1], 97_000)


if __name__ == "__main__":
    unittest.main()
