"""Market-data providers: fixture (offline), yfinance (free, unofficial), IBKR (TWS / IB Gateway).

Every provider returns ``{symbol: {"daily": [...], "intraday": [...]}}`` with
bars in the shape documented in ``ims_core``. Optional third-party packages are
imported lazily; a missing one raises ``MissingDependency`` so the CLI can exit 2.
"""

from __future__ import annotations

import json
import sys
from datetime import date, datetime
from pathlib import Path

from ims_core import ET

try:  # optional: free Yahoo provider
    import yfinance as yf
except ImportError:
    yf = None

try:  # optional: Interactive Brokers provider
    from ib_async import IB, Stock
except ImportError:
    IB = Stock = None


class MissingDependency(RuntimeError):
    pass


class ProviderError(RuntimeError):
    pass


def _parse_fixture_bar(raw: dict) -> dict:
    bar = {k: float(raw[k]) for k in ("o", "h", "l", "c", "v")}
    if "d" in raw:
        bar["d"] = date.fromisoformat(raw["d"])
    else:
        bar["t"] = datetime.fromisoformat(raw["t"]).astimezone(ET)
    return bar


class FixtureProvider:
    name = "fixture"

    def __init__(self, path: Path):
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ProviderError(f"cannot read fixture {path}: {exc}") from exc
        self.data = {
            sym: {
                "daily": [_parse_fixture_bar(b) for b in body.get("daily", [])],
                "intraday": [_parse_fixture_bar(b) for b in body.get("intraday", [])],
            }
            for sym, body in payload.get("symbols", {}).items()
        }

    def fetch(self, symbols: list[str], now: datetime) -> dict:
        return {s: self.data[s] for s in symbols if s in self.data}

    def fetch_history(self, symbols: list[str], days: int) -> dict:
        return self.fetch(symbols, datetime.now(ET))


def _frame_to_bars(frame, daily: bool) -> list[dict]:
    bars = []
    frame = frame.dropna(subset=["Open", "High", "Low", "Close"])
    for idx, row in frame.iterrows():
        bar = {
            "o": float(row["Open"]),
            "h": float(row["High"]),
            "l": float(row["Low"]),
            "c": float(row["Close"]),
            "v": float(row["Volume"] or 0),
        }
        ts = idx.to_pydatetime()
        if daily:
            bar["d"] = ts.date()
        else:
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=ET)
            bar["t"] = ts.astimezone(ET)
        bars.append(bar)
    return bars


class YFinanceProvider:
    """Free Yahoo Finance data via the unofficial ``yfinance`` package.

    Suitable for development and paper monitoring. Quotes can be delayed and the
    endpoint can change without notice; use IBKR for anything you act on.
    """

    name = "yfinance"

    def __init__(self):
        if yf is None:
            raise MissingDependency("yfinance is not installed")
        self._daily_cache: dict[date, dict] = {}

    def _download(self, symbols, **kwargs):
        try:
            return yf.download(
                tickers=symbols,
                group_by="ticker",
                auto_adjust=False,
                progress=False,
                threads=True,
                timeout=20,
                **kwargs,
            )
        except Exception as exc:  # yfinance raises many exception types
            raise ProviderError(f"yfinance download failed: {exc}") from exc

    @staticmethod
    def _pick(frame, sym, multi):
        if frame is None or frame.empty:
            return None
        if multi:
            if sym not in frame.columns.get_level_values(0):
                return None
            return frame[sym]
        return frame

    def fetch(self, symbols: list[str], now: datetime) -> dict:
        today = now.date()
        if today not in self._daily_cache:
            self._daily_cache = {today: self._download(symbols, period="3mo", interval="1d")}
        daily = self._daily_cache[today]
        intra = self._download(symbols, period="5d", interval="5m", prepost=False)
        out = {}
        for sym in symbols:
            d = self._pick(daily, sym, hasattr(daily.columns, "levels"))
            i = self._pick(intra, sym, hasattr(intra.columns, "levels"))
            if d is None or i is None:
                print(f"warning: no yfinance data for {sym}", file=sys.stderr)
                continue
            out[sym] = {"daily": _frame_to_bars(d, True), "intraday": _frame_to_bars(i, False)}
        return out

    def fetch_history(self, symbols: list[str], days: int) -> dict:
        """Yahoo serves 5-minute bars for the last 60 days only."""
        daily = self._download(symbols, period="2y", interval="1d")
        intra = self._download(symbols, period=f"{min(days, 59)}d", interval="5m", prepost=False)
        out = {}
        for sym in symbols:
            d = self._pick(daily, sym, hasattr(daily.columns, "levels"))
            i = self._pick(intra, sym, hasattr(intra.columns, "levels"))
            if d is None or i is None:
                print(f"warning: no yfinance history for {sym}", file=sys.stderr)
                continue
            out[sym] = {"daily": _frame_to_bars(d, True), "intraday": _frame_to_bars(i, False)}
        return out


class IBKRProvider:
    """Interactive Brokers historical bars through a running TWS or IB Gateway.

    Connects read-only: the scanner can never place, modify, or cancel orders.
    Requires a US equities market-data subscription on the IBKR account.
    """

    name = "ibkr"

    def __init__(self, host: str, port: int, client_id: int, timeout: float = 15.0):
        if IB is None:
            raise MissingDependency("ib_async is not installed")
        self.ib = IB()
        try:
            self.ib.connect(host, port, clientId=client_id, timeout=timeout, readonly=True)
        except Exception as exc:
            raise ProviderError(
                f"cannot connect to TWS/IB Gateway at {host}:{port} ({exc}). "
                "Is it running with the API enabled?"
            ) from exc
        self._contracts: dict = {}
        self._daily_cache: dict[tuple[date, str], list[dict]] = {}

    def _contract(self, sym: str):
        if sym not in self._contracts:
            contract = Stock(sym, "SMART", "USD")
            qualified = self.ib.qualifyContracts(contract)
            self._contracts[sym] = qualified[0] if qualified else None
        return self._contracts[sym]

    def _bars(self, contract, duration: str, size: str, end="") -> list:
        return self.ib.reqHistoricalData(
            contract,
            endDateTime=end,
            durationStr=duration,
            barSizeSetting=size,
            whatToShow="TRADES",
            useRTH=True,
            formatDate=2,
            timeout=30,
        )

    def fetch(self, symbols: list[str], now: datetime) -> dict:
        out = {}
        for sym in symbols:
            contract = self._contract(sym)
            if contract is None:
                print(f"warning: IBKR could not resolve {sym}", file=sys.stderr)
                continue
            key = (now.date(), sym)
            if key not in self._daily_cache:
                self._daily_cache[key] = [
                    {
                        "d": b.date
                        if isinstance(b.date, date) and not isinstance(b.date, datetime)
                        else b.date.date(),
                        "o": b.open,
                        "h": b.high,
                        "l": b.low,
                        "c": b.close,
                        "v": float(b.volume),
                    }
                    for b in self._bars(contract, "60 D", "1 day")
                ]
            intraday = [
                {
                    "t": b.date.astimezone(ET),
                    "o": b.open,
                    "h": b.high,
                    "l": b.low,
                    "c": b.close,
                    "v": float(b.volume),
                }
                for b in self._bars(contract, "1 D", "5 mins")
            ]
            out[sym] = {"daily": self._daily_cache[key], "intraday": intraday}
        return out

    def fetch_history(self, symbols: list[str], days: int, chunk_days: int = 5) -> dict:
        """Request 5-minute bars in one-week chunks, newest first, to respect IBKR limits."""
        out = {}
        for sym in symbols:
            contract = self._contract(sym)
            if contract is None:
                print(f"warning: IBKR could not resolve {sym}", file=sys.stderr)
                continue
            daily = [
                {
                    "d": b.date if not isinstance(b.date, datetime) else b.date.date(),
                    "o": b.open, "h": b.high, "l": b.low, "c": b.close, "v": float(b.volume),
                }
                for b in self._bars(contract, "2 Y", "1 day")
            ]  # fmt: skip
            intraday: dict = {}
            end = ""
            remaining = days
            while remaining > 0:
                n = min(chunk_days, remaining)
                chunk = self._bars(contract, f"{n} D", "5 mins", end=end)
                if not chunk:
                    break
                for b in chunk:
                    t = b.date.astimezone(ET)
                    intraday[t] = {
                        "t": t,
                        "o": b.open,
                        "h": b.high,
                        "l": b.low,
                        "c": b.close,
                        "v": float(b.volume),
                    }
                end = min(b.date for b in chunk)
                remaining -= n
                self.ib.sleep(1)
            out[sym] = {"daily": daily, "intraday": [intraday[k] for k in sorted(intraday)]}
            print(f"  {sym}: {len(intraday)} bars", file=sys.stderr)
        return out

    def close(self) -> None:
        self.ib.disconnect()
