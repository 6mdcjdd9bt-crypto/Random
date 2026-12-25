# Paper-Trading-Bot

Handelt den US-Aktien-ETF SPY automatisch mit **Spielgeld** und echten Echtzeitkursen über [Alpaca](https://alpaca.markets).

## Ehrliches Ergebnis vorab

Backtest mit echten Stundenkursen, 0,02 % Kosten je Order, ohne Steuern und Zinsen:

| Okt. 1998 bis März 2021 | pro Jahr | gesamt | größter Verlust |
|---|---|---|---|
| Bot | 2,0 % | 56 % | 21 % |
| SPY kaufen und halten | 8,0 % | 466 % | 55 % |

Der Bot schwankt weniger, verdient aber viel weniger als stures Halten. **Er ist zum Lernen da und kein Grund, echtes Geld einzusetzen.**
Reines Daytrading (Kauf und Verkauf am selben Tag) schnitt in den Vorversuchen noch schlechter ab und verlor nach Kosten Geld.

## Regeln

- **Kauf:** Kurs über dem 200-Tage-Schnitt und kurzfristig stark gefallen (RSI(2) unter 10)
- **Verkauf:** Kurs über dem 5-Tage-Schnitt, meist nach einigen Tagen
- **Zeitpunkt:** einmal täglich, eine Stunde vor Börsenschluss (normalerweise 21 Uhr deutscher Zeit), mit dem Echtzeitkurs
- **Risiko:** höchstens 95 % investiert, Stop 8 % unter Kaufkurs (liegt beim Broker), Verkauf ab 3 % Tagesverlust des Kontos.
  Bei Kurssprüngen kann der Verlust größer ausfallen.

Die Werte stehen oben in `bot.py`.

## Backtest starten

Braucht Python 3.11 oder neuer, sonst nichts, auch keine Anmeldung:

```
python bot.py backtest
```

Das Ergebnis steht danach in `backtest.html`.

## Live mit Spielgeld

1. Bei Alpaca kostenlos registrieren und im **Paper**-Bereich API-Schlüssel erzeugen. Am besten ein eigenes Paper-Konto nur für den Bot nutzen.
2. Schlüssel setzen, nie in eine Datei im Repo schreiben:
   ```
   # Mac/Linux
   export APCA_API_KEY_ID=...
   export APCA_API_SECRET_KEY=...
   # Windows PowerShell
   $env:APCA_API_KEY_ID="..."
   $env:APCA_API_SECRET_KEY="..."
   ```
3. `python bot.py run`

Der Bot fragt alle 15 Sekunden den Echtzeitkurs ab und schreibt alle 5 Minuten `dashboard.html`, Ereignisse stehen in `bot.log`.
Der Rechner muss dafür laufen. Fällt er aus, bleibt nur der Stop beim Broker aktiv, nicht die Tagesgrenze.

**Not-Aus:** Datei `STOP` in diesem Ordner anlegen. Der laufende Bot verkauft alles und kauft nichts mehr, bis sie gelöscht ist.

`python bot.py backtest --alpaca` testet mit den eigenen Schlüsseln von 2016 bis gestern (unter Windows vorher `pip install tzdata`).

## Grenzen

- Die Gratis-Echtzeitkurse stammen nur von der Börse IEX und weichen leicht vom Gesamtmarkt ab.
- Spielgeld-Orders werden meist besser ausgeführt als echte.
- US-ETFs wie SPY sind für Privatanleger in der EU in der Regel nicht kaufbar. Für echtes Geld wären ein europäischer ETF und ein anderer Broker nötig, dann müsste alles neu getestet werden.
- In den Kursdaten vor 2008 stecken falsche Tiefstkurse. Offensichtliche Ausreißer werden bereinigt.

## Tests

```
python -m unittest
```

Keine Anlageberatung.
