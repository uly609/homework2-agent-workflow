from __future__ import annotations


def parse_positive_int(raw: str) -> int:
    value = int(raw)
    if value <= 0:
        raise ValueError("value must be positive")
    return value
