"""Conservative matching of two lists of Ruff observations, never rule counts alone."""

from collections import Counter

from .core import MappingError, Point


def _key(d):
    return d.get("code"), d.get("severity"), d["message"]


def _span(d):
    return tuple(
        d[pos][k] for pos in ("location", "end_location") for k in ("row", "column")
    )


def compare(old, before, new, after):
    """Return one disposition per head observation. Never suppress an uncertain match.

    Absence refers to this pair of lint runs, not the moment a defect was introduced.
    """

    def identities(m):
        return Counter(c.id for c in m.cells if c.id)

    old_ids, new_ids = identities(old), identities(new)
    previous = {}
    for c in old.cells:
        if c.id and old_ids[c.id] == new_ids[c.id] == 1:
            previous[c.id] = c.source

    # Legacy nbformat-4 files predate IDs. Only trust an ID-less slot if
    # the full ordered layout survives and its code text occurs just once.
    # Report observation continuity, not execution state or logical ancestry.
    positional = set()
    if (
        any(c.id is None for c in old.cells)
        and len(old.cells) == len(new.cells)
        and all(
            a.cell_type in ("code", "markdown", "raw")
            and a.cell_type == b.cell_type
            and a.id == b.id
            and a.source == b.source
            for a, b in zip(old.cells, new.cells)
        )
    ):
        occurrences = Counter(c.source for c in old.cells)
        positional = {
            i
            for i, c in enumerate(old.cells, 1)
            if c.id is None and c.cell_type == "code" and occurrences[c.source] == 1
        }

    def eligible(m, d):
        cell = d.get("cell")
        if type(cell) is not int or not 1 <= cell <= len(m.cells):
            return None
        c = m.cells[cell - 1]
        if cell in positional:
            anchor = ("slot", cell)
        elif c.id in previous and c.source == previous[c.id]:
            anchor = ("id", c.id)
        else:
            return None
        try:
            s, sc, e, ec = _span(d)
            m.region(cell, Point(s, sc), Point(e, ec))
        except (MappingError, KeyError, TypeError):
            return None
        return (anchor, _key(d), (s, sc, e, ec))

    if any(
        not d.get("cell") or d.get("code") in (None, "invalid-syntax", "E902", "E999")
        for d in before
    ):
        raise MappingError(
            "baseline includes a file-level/read/syntax diagnostic; no comparison produced"
        )
    keys = {_key(d) for d in before}
    counts = Counter(k for d in before if (k := eligible(old, d)) is not None)
    outcomes = []
    for d in after:
        sig = eligible(new, d)
        if sig is not None and counts[sig]:
            counts[sig] -= 1
            outcomes.append(
                (
                    "matched",
                    (
                        "same ID-less slot in unchanged ordered cell layout, unique code source, identical diagnostic and span"
                        if sig[0][0] == "slot"
                        else "same unique cell ID, unchanged cell source, identical diagnostic and span"
                    ),
                )
            )
        elif sig is not None:
            outcomes.append(
                ("new_observation", "not in baseline at this unchanged cell and span")
            )
        elif (
            _key(d) not in keys
            and d.get("cell")
            and d.get("code") not in (None, "invalid-syntax", "E902", "E999")
        ):
            outcomes.append(
                (
                    "new_observation",
                    "rule, severity and message not observed anywhere in baseline",
                )
            )
        else:
            outcomes.append(
                ("needs_review", "cannot establish a matching prior occurrence")
            )
    return outcomes
