from .base import Signal, Direction, Strategy
from .orb import OpeningRangeBreakout
from .vwap_reversion import VwapReversion
from .momentum import EmaMomentum

STRATEGIES = {
    "orb": OpeningRangeBreakout,
    "vwap": VwapReversion,
    "momentum": EmaMomentum,
}


def build_strategy(name: str, **kwargs) -> Strategy:
    try:
        return STRATEGIES[name.lower()](**kwargs)
    except KeyError:
        raise ValueError(f"Unknown strategy '{name}'. Choose from: {', '.join(STRATEGIES)}")
