# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

"""The filter translator, and the property that pushdown never changes a result.

A pushed predicate that drops a matching row, or keeps a non-matching row
without the Python re-check, returns wrong drawers to the user. The property
tests compare every result with MemPalace's own evaluator.
"""

import tempfile
from unittest.mock import patch

import pytest
from hypothesis import given
from hypothesis import strategies as st
from mempalace.backends import PalaceRef
from mempalace.backends._filters import matches_where

from mempalace_lancedb import LanceBackend, LanceCollection
from mempalace_lancedb._sql import quote, translate


@pytest.mark.parametrize(
    ("where", "pushed", "exact"),
    [
        (None, False, True),
        ({"wing": "a"}, True, True),
        ({"wing": {"$in": ["a", "b"]}}, True, True),
        ({"wing": {"$in": []}}, True, True),
        # Not a promoted column: nothing is pushed and Python decides.
        ({"n": 1}, False, False),
        # $ne matches rows without the key, which SQL cannot express exactly.
        ({"wing": {"$ne": "a"}}, False, False),
        # A non-string operand never equals a promoted (string-only) column.
        ({"wing": 5}, False, False),
        # $and pushes its exact part as a superset and reports itself inexact.
        ({"$and": [{"wing": "a"}, {"n": {"$gt": 1}}]}, True, False),
        ({"$or": [{"wing": "a"}, {"room": "x"}]}, True, True),
        # One inexact branch would make the pushed OR drop matching rows.
        ({"$or": [{"wing": "a"}, {"n": 1}]}, False, False),
    ],
)
def test_translate_pushes_only_what_sql_answers_exactly(where, pushed, exact):
    sql, is_exact = translate(where)
    assert (sql is not None, is_exact) == (pushed, exact)


def test_translate_compares_stored_form():
    # A filter operand that needs escaping is compared in its stored form.
    sql, _ = translate({"wing": "nul\x00"})
    assert sql is not None and "nul\x00" not in sql


def test_translate_can_hide_columns_from_scalar_indexes():
    where = {"$and": [{"wing": "a"}, {"$or": [{"room": "x"}, {"room": {"$in": ["y"]}}]}]}
    sql, exact = translate(where, indexed=False)
    assert exact
    assert sql is not None and sql.count("|| '')") == 3


def test_quote_doubles_embedded_quotes():
    assert quote("o'k") == "'o''k'"


_KEYS = ["wing", "room", "n", "flag"]
_SCALARS = st.one_of(
    st.sampled_from(["a", "b", "o'k", ""]),
    st.integers(min_value=-2, max_value=2),
    st.booleans(),
)
_METADATA = st.dictionaries(st.sampled_from(_KEYS), _SCALARS, max_size=4)


def _leaf():
    op = st.sampled_from(["$eq", "$ne", "$in", "$nin", "$gt", "$gte", "$lt", "$lte"])
    return st.builds(
        lambda key, op, value, values: {key: {op: values if op in ("$in", "$nin") else value}},
        st.sampled_from(_KEYS),
        op,
        _SCALARS,
        st.lists(_SCALARS, max_size=3),
    ) | st.builds(lambda key, value: {key: value}, st.sampled_from(_KEYS), _SCALARS)


_WHERE = st.recursive(
    _leaf(),
    lambda children: st.one_of(
        st.builds(lambda c: {"$and": c}, st.lists(children, max_size=3)),
        st.builds(lambda c: {"$or": c}, st.lists(children, max_size=3)),
    ),
    max_leaves=6,
)


@pytest.mark.fuzz
@given(rows=st.lists(_METADATA, min_size=1, max_size=12), where=_WHERE)
def test_get_matches_the_python_evaluator(rows, where):
    with tempfile.TemporaryDirectory() as path:
        backend = LanceBackend()
        try:
            col = backend.get_collection(
                palace=PalaceRef(id=path, local_path=path),
                collection_name="mempalace_drawers",
                create=True,
            )
            ids = [f"r{i}" for i in range(len(rows))]
            col.add(
                ids=ids,
                documents=["doc"] * len(rows),
                metadatas=rows,
                embeddings=[[1.0, 0.0]] * len(rows),
            )
            expected = {
                doc_id for doc_id, meta in zip(ids, rows, strict=True) if matches_where(meta, where)
            }
            assert set(col.get(where=where).ids) == expected
            # The query is answered with and without the scalar indexes.
            for scan in (False, True):
                with patch.object(LanceCollection, "_scan_scope", return_value=scan):
                    hits = col.query(
                        query_embeddings=[[1.0, 0.0]], n_results=len(rows), where=where
                    )
                assert set(hits.ids[0]) == expected
        finally:
            backend.close()
