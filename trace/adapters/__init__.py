from .cai import parse_cai
from .cairn import parse_cairn
from .pat_events import parse_pat_events
from .pentagi import parse_pentagi
from .strix import parse_strix

ADAPTERS = {
    "cai": parse_cai,
    "cairn": parse_cairn,
    "pat_events": parse_pat_events,
    "pentagi": parse_pentagi,
    "strix": parse_strix,
}

__all__ = [
    "ADAPTERS",
    "parse_cai",
    "parse_cairn",
    "parse_pat_events",
    "parse_pentagi",
    "parse_strix",
]
