from .base import Signal, Direction, Strategy
from .orb import OpeningRangeBreakout
from .vwap_reversion import VwapReversion
from .momentum import EmaMomentum
from .ema_cross import EmaCross

STRATEGIES = {
    "orb": OpeningRangeBreakout,
    "vwap": VwapReversion,
    "momentum": EmaMomentum,
    "ema_cross": EmaCross,
}


def build_strategy(name: str, **kwargs) -> Strategy:
    try:
        return STRATEGIES[name.lower()](**kwargs)
    except KeyError:
        raise ValueError(f"Unknown strategy '{name}'. Choose from: {', '.join(STRATEGIES)}")
