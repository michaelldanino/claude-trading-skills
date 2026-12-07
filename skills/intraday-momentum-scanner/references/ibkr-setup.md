# IBKR and Telegram Setup

## Interactive Brokers

The scanner talks to TWS or IB Gateway running on the same machine (or a reachable host). It connects with `readonly=True`, so the API session cannot place, modify or cancel orders.

1. Install TWS or IB Gateway and log in. Start with the **paper trading** login.
2. In TWS: *File -> Global Configuration -> API -> Settings*:
   - Enable **ActiveX and Socket Clients**.
   - Tick **Read-Only API**.
   - Note the **Socket port**: 7497 (TWS paper), 7496 (TWS live), 4002 (Gateway paper), 4001 (Gateway live).
   - Keep **Allow connections from localhost only** ticked.
3. Market data: historical intraday bars for US stocks need a market-data subscription on the account (for a non-professional, the US securities bundle in *Settings -> Market Data Subscriptions* in Client Portal). Paper accounts share the live account's subscriptions once shared in Client Portal settings.
4. Install the client library: `pip install ib_async`.
5. Test: `python3 skills/intraday-momentum-scanner/scripts/intraday_scanner.py --provider ibkr --ibkr-port 7497 --symbols AAPL`.

Notes:
- Use a `--ibkr-client-id` that no other API application is using.
- Daily context is requested once per symbol per day; intraday bars once per scan. Keep watchlists modest (<= 60 symbols) and `--interval` >= 60 seconds to respect IBKR pacing limits.
- TWS restarts daily; run the scanner after the restart window.

## Telegram

1. In Telegram, message **@BotFather**, send `/newbot` and copy the token.
2. Send any message to your new bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id`.
3. Export the values (never commit them):

   ```bash
   export TELEGRAM_BOT_TOKEN=...
   export TELEGRAM_CHAT_ID=...
   ```

4. Add `--telegram` (and `--lang he` for Hebrew messages). A failed delivery is logged and the scan continues.
