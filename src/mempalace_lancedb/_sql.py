# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

"""Translation of MemPalace ``where`` filters into Lance SQL predicates.

Only the part of a filter whose SQL result is identical to MemPalace's
Python evaluator is translated: equality and membership against a string,
on a promoted column. A promoted column holds a metadata value only when that
value is a string, so ``col = 'x'`` is true exactly when the value is the
string ``'x'``, and a NULL column (key missing, or a non-string value) is
false, as it is in Python. ``$ne``, ``$nin`` and range operators are never
translated, because their missing-key and mixed-type rules have no exact SQL
form.

A clause that cannot be translated is left to the caller, who re-checks every
candidate row in Python. A ``$and`` translates the children it can and
reports itself inexact, which keeps the pushed predicate a superset of the
matching rows.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from mempalace.stored_text import encode_filter

# Metadata keys copied into their own columns so filters on them run in Lance.
# They are the keys MemPalace filters and orders drawers by.
PROMOTED_FIELDS: tuple[str, ...] = ("wing", "room", "source_file", "filed_at")


def quote(value: str) -> str:
    """A SQL string literal for ``value``, with embedded quotes doubled."""
    return "'" + value.replace("'", "''") + "'"


def id_in(ids: Iterable[str]) -> str:
    """A predicate matching rows whose ``id`` is one of ``ids``."""
    return "id IN (" + ", ".join(quote(doc_id) for doc_id in ids) + ")"


def _membership(column: str, values: list[str]) -> str:
    """``column IN (...)``, or ``false`` when there are no values."""
    if not values:
        return "false"
    return f"{column} IN (" + ", ".join(quote(v) for v in values) + ")"


def _field_clause(key: str, expected: Any, *, indexed: bool) -> tuple[str | None, bool]:
    """The predicate for one metadata key, and whether it is exact."""
    if key not in PROMOTED_FIELDS:
        return None, False
    # ``key || ''`` has the value of ``key``, and is NULL when it is NULL, but
    # a scalar index on the column cannot answer it.
    column = key if indexed else f"({key} || '')"
    ops = expected if isinstance(expected, dict) else {"$eq": expected}
    parts: list[str] = []
    exact = True
    for op, operand in ops.items():
        stored = encode_filter(operand)
        if op == "$eq" and isinstance(stored, str):
            parts.append(f"{column} = {quote(stored)}")
        elif (
            op == "$in"
            and isinstance(stored, (list, tuple))
            and all(isinstance(value, str) for value in stored)
        ):
            parts.append(_membership(column, list(stored)))
        else:
            exact = False
    if not parts:
        return None, False
    return " AND ".join(parts), exact


def _or_clause(clauses: list[Any], *, indexed: bool) -> tuple[str | None, bool]:
    """The predicate for a ``$or``, pushed only when every branch is exact.

    An inexact branch would make the pushed predicate a subset and drop
    matching rows.
    """
    parts: list[str] = []
    for clause in clauses:
        sql, exact = translate(clause, indexed=indexed)
        if not exact:
            return None, False
        if sql is None:
            # An exact branch with no predicate matches every row.
            return None, True
        parts.append(f"({sql})")
    if not parts:
        return "false", True
    return " OR ".join(parts), True


def translate(where: Any, *, indexed: bool = True) -> tuple[str | None, bool]:
    """Translate ``where`` into a Lance predicate.

    Args:
        where: A MemPalace metadata filter.
        indexed: Whether Lance may answer the predicate from a scalar index. The
            rows it selects are the same either way.

    Returns:
        ``(predicate, exact)``. ``predicate`` is ``None`` when nothing
        constrains the rows in SQL. ``exact`` is true when the predicate (or
        its absence) selects exactly the rows MemPalace's evaluator would;
        otherwise the predicate selects a superset and every row it returns
        MUST be re-checked in Python.
    """
    if not where:
        return None, True
    if not isinstance(where, dict):
        return None, False
    parts: list[str] = []
    exact = True
    for key, expected in where.items():
        if key == "$and":
            sql, child_exact = _and_clause(list(expected or []), indexed=indexed)
        elif key == "$or":
            sql, child_exact = _or_clause(list(expected or []), indexed=indexed)
        elif key.startswith("$"):
            sql, child_exact = None, False
        else:
            sql, child_exact = _field_clause(key, expected, indexed=indexed)
        if sql is not None:
            parts.append(f"({sql})")
        exact = exact and child_exact
    return (" AND ".join(parts) if parts else None), exact


def _and_clause(clauses: list[Any], *, indexed: bool) -> tuple[str | None, bool]:
    """The predicate for a ``$and``; inexact when any child is."""
    parts: list[str] = []
    exact = True
    for clause in clauses:
        sql, child_exact = translate(clause, indexed=indexed)
        if sql is not None:
            parts.append(f"({sql})")
        exact = exact and child_exact
    return (" AND ".join(parts) if parts else None), exact
