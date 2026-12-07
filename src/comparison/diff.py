"""Turn aligned clause pairs into supported differences."""
from __future__ import annotations

from dataclasses import dataclass, field

from src.comparison.align import ClauseItem
from src.core.text import extract_quantities, normalise_ws

_DAY_FAMILY = {"day": "day", "business_day": "day"}


@dataclass
class RawDifference:
    kind: str                          # changed | only_in_a | only_in_b | unchanged
    a: ClauseItem | None
    b: ClauseItem | None
    quantity_changes: list[str] = field(default_factory=list)

    @property
    def topic(self) -> str:
        item = self.a or self.b
        if item is None:
            return ""
        return " ".join(p for p in (item.section, f"clause {item.label}" if item.label else "") if p)


def quantity_changes(a_text: str, b_text: str) -> list[str]:
    def by_unit(text: str) -> dict[str, list]:
        units: dict[str, list] = {}
        for quantity in extract_quantities(text):
            units.setdefault(_DAY_FAMILY.get(quantity.unit, quantity.unit), []).append(quantity)
        return units

    ua, ub = by_unit(a_text), by_unit(b_text)
    changes = []
    for unit in ua.keys() & ub.keys():
        values_a, values_b = {q.value for q in ua[unit]}, {q.value for q in ub[unit]}
        if values_a != values_b:
            changes.append(f"{ua[unit][0].raw} -> {ub[unit][0].raw}")
    return sorted(changes)


def diff_pairs(pairs: list[tuple[ClauseItem | None, ClauseItem | None]]) -> list[RawDifference]:
    differences: list[RawDifference] = []
    for a, b in pairs:
        if a is not None and b is not None:
            if normalise_ws(a.text).lower() == normalise_ws(b.text).lower():
                differences.append(RawDifference("unchanged", a, b))
            else:
                differences.append(RawDifference("changed", a, b, quantity_changes(a.text, b.text)))
        elif a is not None:
            differences.append(RawDifference("only_in_a", a, None))
        elif b is not None:
            differences.append(RawDifference("only_in_b", None, b))
    order = {"changed": 0, "only_in_b": 1, "only_in_a": 2, "unchanged": 3}
    differences.sort(key=lambda d: (order[d.kind], 0 if d.quantity_changes else 1))
    return differences
