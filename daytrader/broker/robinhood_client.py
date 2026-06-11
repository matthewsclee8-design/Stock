"""Robinhood equity adapter via robin_stocks.

IMPORTANT — read before using:

* Robinhood publishes no official trading API. `robin_stocks` drives the same
  private endpoints the mobile/web apps use. Automating them violates
  Robinhood's Terms of Service and can get an account flagged, restricted, or
  closed. There is no paper/sandbox mode — every order here is real money.
* Login uses your real credentials plus, optionally, an inline TOTP code minted
  from the seed in your OS keychain (see daytrader/secrets_store.py). That makes
  login headless at the cost of collapsing 2FA into a single factor on this
  machine. Deliberate tradeoff; documented in SKILL.md.
* Equities are long-only here. Retail Robinhood accounts cannot short, so a
  bearish signal is treated by the engine as "exit if held," never as a short.

robin_stocks and pyotp are imported lazily inside methods so this module (and
the dry-run engine path) import cleanly without them or any network.
"""
from __future__ import annotations

import logging

from ..config import Settings
from ..secrets_store import get_credentials

log = logging.getLogger(__name__)


class RobinhoodBroker:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._logged_in = False
        self._instrument_urls: dict[str, str] = {}
        self._login()

    # ---------- session ----------

    def _login(self) -> None:
        try:
            import robin_stocks.robinhood as rh
        except ImportError as e:  # pragma: no cover - environment dependent
            raise RuntimeError(
                "robin_stocks is required for live Robinhood trading. "
                "Install it with: pip install robin_stocks pyotp"
            ) from e

        username, password, seed = get_credentials(self.settings.rh_keychain_service)
        mfa_code = None
        if seed:
            import pyotp
            mfa_code = pyotp.TOTP(seed).now()
        # store_session caches the auth token locally so we are not re-prompting
        # on every restart; the token file lives under ~/.tokens (robin_stocks).
        rh.login(username, password, mfa_code=mfa_code, store_session=True)
        self._logged_in = True
        log.info("Robinhood session established (LIVE — real money)")

    # ---------- account ----------

    def equity(self) -> float:
        import robin_stocks.robinhood as rh
        prof = rh.profiles.load_portfolio_profile() or {}
        val = prof.get("equity") or prof.get("extended_hours_equity") or 0
        return float(val)

    def buying_power(self) -> float:
        import robin_stocks.robinhood as rh
        prof = rh.profiles.load_account_profile() or {}
        return float(prof.get("buying_power", 0) or 0)

    def positions(self) -> dict[str, float]:
        """Symbol -> share quantity for open long equity positions."""
        import robin_stocks.robinhood as rh
        holdings = rh.account.build_holdings() or {}
        out: dict[str, float] = {}
        for sym, h in holdings.items():
            qty = float(h.get("quantity", 0) or 0)
            if qty > 0:
                out[sym] = qty
        return out

    def latest_price(self, symbol: str) -> float:
        import robin_stocks.robinhood as rh
        prices = rh.stocks.get_latest_price(symbol)
        if not prices or prices[0] is None:
            raise RuntimeError(f"No price for {symbol}")
        return float(prices[0])

    # ---------- orders ----------

    def buy_market(self, symbol: str, qty: int) -> dict:
        import robin_stocks.robinhood as rh
        res = rh.orders.order_buy_market(symbol, qty, timeInForce="gfd")
        log.info("BUY %s x%d -> order %s", symbol, qty, _order_id(res))
        return res

    def sell_market(self, symbol: str, qty: float) -> dict:
        import robin_stocks.robinhood as rh
        res = rh.orders.order_sell_market(symbol, qty, timeInForce="gfd")
        log.info("SELL %s x%s -> order %s", symbol, qty, _order_id(res))
        return res

    def place_stop_loss(self, symbol: str, qty: int, stop_price: float) -> dict:
        """Resting broker-side protective stop. This is the safety net that
        survives the engine dying: even if this process is killed, the stop
        order stays live on Robinhood's servers."""
        import robin_stocks.robinhood as rh
        res = rh.orders.order_sell_stop_loss(symbol, qty, round(stop_price, 2), timeInForce="gtc")
        log.info("STOP-LOSS %s x%d @ %.2f -> order %s", symbol, qty, stop_price, _order_id(res))
        return res

    def cancel_symbol_orders(self, symbol: str) -> int:
        """Cancel all resting orders for one symbol (e.g. the stop before we
        sell to take profit). Returns the count cancelled."""
        import robin_stocks.robinhood as rh
        url = self._instrument_url(symbol)
        cancelled = 0
        for order in rh.orders.get_all_open_stock_orders() or []:
            if order.get("instrument") == url:
                rh.orders.cancel_stock_order(order["id"])
                cancelled += 1
        if cancelled:
            log.info("Cancelled %d resting order(s) for %s", cancelled, symbol)
        return cancelled

    def close_position(self, symbol: str) -> dict | None:
        """Cancel resting orders then market-sell the full position."""
        self.cancel_symbol_orders(symbol)
        qty = self.positions().get(symbol, 0)
        if qty <= 0:
            log.info("No %s position to close", symbol)
            return None
        return self.sell_market(symbol, qty)

    # ---------- helpers ----------

    def _instrument_url(self, symbol: str) -> str:
        if symbol not in self._instrument_urls:
            import robin_stocks.robinhood as rh
            data = rh.stocks.get_instruments_by_symbols(symbol)
            if not data or not data[0].get("url"):
                raise RuntimeError(f"Could not resolve instrument URL for {symbol}")
            self._instrument_urls[symbol] = data[0]["url"]
        return self._instrument_urls[symbol]


def _order_id(res: object) -> str:
    if isinstance(res, dict):
        return str(res.get("id") or res.get("detail") or "?")
    return "?"
