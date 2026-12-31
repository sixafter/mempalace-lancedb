# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

"""Behavior MemPalace depends on that the shared conformance checks do not cover."""

import importlib.metadata
import json
import os
import random
from datetime import timedelta

import pytest
from mempalace.backends.base import (
    BackendClosedError,
    BackendError,
    CollectionNotInitializedError,
    DimensionMismatchError,
    EmbedderIdentity,
    PalaceNotFoundError,
    UnsupportedFilterError,
    UnsupportedMaintenanceKindError,
)
from mempalace.timeutil import recency_key

from mempalace_lancedb import LanceBackend
from mempalace_lancedb import backend as backend_module
from mempalace_lancedb.backend import MANIFEST_FILENAME

E1 = [1.0, 0.0, 0.0]
E2 = [0.0, 1.0, 0.0]
E3 = [0.7, 0.7, 0.0]


def _add(col, rows):
    """Add (id, document, metadata, embedding) rows."""
    col.add(
        ids=[r[0] for r in rows],
        documents=[r[1] for r in rows],
        metadatas=[r[2] for r in rows],
        embeddings=[r[3] for r in rows],
    )


def test_entry_point_registers_backend():
    # MemPalace finds third-party backends only through this entry point.
    points = importlib.metadata.entry_points(group="mempalace.backends")
    assert {p.name: p.load() for p in points}.get("lance") is LanceBackend


def test_data_survives_a_new_backend_instance(backend, palace, collection):
    _add(collection, [("a", "persisted", {"wing": "w"}, E1)])
    backend.close()

    reopened = LanceBackend()
    try:
        col = reopened.get_collection(palace=palace, collection_name="mempalace_drawers")
        got = col.get(ids=["a"])
        assert got.documents == ["persisted"]
        assert got.metadatas == [{"wing": "w"}]
    finally:
        reopened.close()


def test_text_that_needs_escaping_round_trips(collection):
    # NUL and lone surrogates cannot be stored verbatim; the stored-text
    # encoding MUST be invisible to callers, including in filters.
    weird = "nul\x00 and \udcff surrogate"
    _add(collection, [("a", weird, {"wing": weird, "note": "\x00"}, E1)])
    got = collection.get(where={"wing": weird})
    assert got.ids == ["a"]
    assert got.documents == [weird]
    assert got.metadatas == [{"wing": weird, "note": "\x00"}]


def test_add_keeps_an_existing_record_and_upsert_replaces_it(collection):
    _add(collection, [("a", "first", {"wing": "w", "room": "r"}, E1)])
    _add(collection, [("a", "second", {"wing": "x"}, E2)])
    assert collection.get(ids=["a"]).documents == ["first"]

    collection.upsert(ids=["a"], documents=["third"], metadatas=[{"wing": "y"}], embeddings=[E2])
    got = collection.get(ids=["a"], include=["documents", "metadatas", "embeddings"])
    assert got.documents == ["third"]
    # upsert replaces metadata whole; it does not merge.
    assert got.metadatas == [{"wing": "y"}]
    assert got.embeddings == [pytest.approx(E2)]
    assert collection.count() == 1


def test_update_merges_metadata_and_keeps_the_vector(collection):
    _add(collection, [("a", "doc", {"wing": "w", "room": "r"}, E1)])
    collection.update(ids=["a"], metadatas=[{"room": "moved"}])
    got = collection.get(ids=["a"], include=["metadatas", "embeddings"])
    assert got.metadatas == [{"wing": "w", "room": "moved"}]
    assert got.embeddings == [pytest.approx(E1)]
    # The promoted column follows the merged value, so filters see the move.
    assert collection.get(where={"room": "moved"}).ids == ["a"]


def test_dimension_is_fixed_by_the_first_write(collection):
    _add(collection, [("a", "doc", {}, E1)])
    with pytest.raises(DimensionMismatchError):
        _add(collection, [("b", "doc", {}, [1.0, 0.0])])
    with pytest.raises(DimensionMismatchError):
        collection.query(query_embeddings=[[1.0, 0.0]])


def test_query_ranks_by_cosine_distance(collection):
    _add(collection, [("a", "x", {}, E1), ("b", "y", {}, E2), ("c", "z", {}, E3)])
    result = collection.query(query_embeddings=[E1], n_results=3)
    assert result.ids == [["a", "c", "b"]]
    assert result.distances[0][0] == pytest.approx(0.0, abs=1e-6)
    assert result.distances[0][2] == pytest.approx(1.0, abs=1e-6)


def test_filtered_query_finds_matches_ranked_far_down(collection):
    # Only far rows match a filter that runs in Python; the search MUST keep
    # widening instead of returning fewer than n_results.
    near = [(f"near{i}", "n", {"n": 0}, E1) for i in range(300)]
    far = [(f"far{i}", "f", {"n": 9}, E2) for i in range(5)]
    _add(collection, near + far)
    result = collection.query(query_embeddings=[E1], n_results=5, where={"n": {"$gt": 1}})
    assert sorted(result.ids[0]) == sorted(r[0] for r in far)


def test_query_on_an_unwritten_collection_is_empty(collection):
    result = collection.query(query_embeddings=[E1, E2], n_results=3)
    assert result.ids == [[], []]


def test_unknown_operator_is_refused(collection):
    _add(collection, [("a", "x", {"wing": "w"}, E1)])
    with pytest.raises(UnsupportedFilterError):
        collection.get(where={"wing": {"$regex": "w"}})


def test_get_pages_in_a_stable_order(collection):
    _add(collection, [(f"d{i}", "x", {"wing": "w"}, E1) for i in range(10)])
    pages = [collection.get(where={"wing": "w"}, limit=3, offset=o).ids for o in (0, 3, 6, 9)]
    flat = [doc_id for page in pages for doc_id in page]
    assert sorted(flat) == sorted(f"d{i}" for i in range(10))
    assert collection.get(limit=0).ids == []


def test_where_document_filters_on_the_decoded_text(collection):
    _add(collection, [("a", "alpha beta", {}, E1), ("b", "gamma", {}, E2)])
    assert collection.get(where_document={"$contains": "beta"}).ids == ["a"]


def test_delete_by_where_removes_only_matches(collection):
    _add(collection, [("a", "x", {"wing": "w"}, E1), ("b", "y", {"wing": "v"}, E2)])
    collection.delete(where={"wing": "w"})
    assert collection.get().ids == ["b"]


def test_lexical_search_ranks_by_term_match(collection):
    _add(
        collection,
        [
            ("a", "sailing the reef passage", {"wing": "w"}, E1),
            ("b", "engine maintenance log", {"wing": "w"}, E2),
            ("c", "reef anchorage", {"wing": "v"}, E3),
        ],
    )
    hits = collection.lexical_search(query="reef", n_results=5).hits
    assert {hit.id for hit in hits} == {"a", "c"}
    scoped = collection.lexical_search(query="reef", n_results=5, where={"wing": "w"}).hits
    assert [hit.id for hit in scoped] == ["a"]
    assert scoped[0].metadata == {"wing": "w"}


def test_get_recent_orders_by_instant_across_timestamp_forms(collection):
    # Naive local and UTC-suffixed timestamps MUST interleave by instant,
    # and records without the field come last.
    _add(
        collection,
        [
            ("old", "x", {"filed_at": "2026-01-01T00:00:00Z"}, E1),
            ("new", "x", {"filed_at": "2026-06-01T00:00:00Z"}, E1),
            ("mid", "x", {"filed_at": "2026-03-01T00:00:00"}, E1),
            ("none", "x", {}, E1),
        ],
    )
    assert collection.get_recent(limit=4).ids == ["new", "mid", "old", "none"]
    assert collection.get_recent(limit=1).ids == ["new"]


@pytest.mark.parametrize("junk", [None, "not a date"])
def test_get_recent_matches_a_full_ordering(collection, junk):
    # Only rows above a text floor are parsed; the answer MUST equal ordering
    # every row by instant, across zones, forms and leading whitespace.
    stamps = [f"2026-03-{day:02d}T12:00:00Z" for day in range(1, 21)]
    stamps += [
        "2026-03-20T23:30:00-14:00",  # the newest instant, but not the newest text
        "2026-03-21T01:00:00+14:00",  # the newest text, but an older instant
        " 2026-03-20T18:00:00Z",
        "20260320T190000Z",
        "2026-03-20",
        "",
    ]
    if junk:
        stamps.append(junk)
    rows = [(f"d{i}", "x", {"filed_at": stamp}, E1) for i, stamp in enumerate(stamps)]
    _add(collection, [*rows, ("missing", "x", {}, E1), ("number", "x", {"filed_at": 5}, E1)])
    everything = collection.get(include=["metadatas"])
    order = sorted(
        zip(everything.ids, everything.metadatas, strict=True),
        key=lambda row: recency_key(row[1].get("filed_at")),
        reverse=True,
    )
    expected = [doc_id for doc_id, _ in order]
    for limit in (1, 2, 5, 10, len(expected)):
        assert collection.get_recent(limit=limit).ids == expected[:limit]


def test_facet_counts_include_values_that_are_not_strings(collection):
    _add(
        collection,
        [
            ("a", "x", {"wing": "w"}, E1),
            ("b", "x", {"wing": "w"}, E1),
            ("c", "x", {"wing": "v"}, E1),
            ("d", "x", {"wing": 7}, E1),
            ("e", "x", {}, E1),
        ],
    )
    assert collection.facet_counts("wing") == {"w": 2, "7": 1, "v": 1}
    assert collection.facet_counts("wing", where={"wing": "v"}) == {"v": 1}


def test_iter_metadata_answers_the_mined_file_prefetch(collection):
    _add(
        collection,
        [
            ("a", "x", {"wing": "w", "source_file": "/a.md"}, E1),
            ("b", "x", {"wing": "v", "source_file": "/b.md"}, E1),
            ("c", "x", {"wing": "w"}, E1),
        ],
    )
    rows = list(collection.iter_metadata(("source_file",), require_key="source_file"))
    assert sorted(r["source_file"] for r in rows) == ["/a.md", "/b.md"]
    scoped = list(
        collection.iter_metadata(("source_file",), require_key="source_file", equals={"wing": "w"})
    )
    assert scoped == [{"source_file": "/a.md"}]
    assert list(collection.iter_metadata(equals={"wing": []})) == []


def test_embedder_identity_persists_in_the_manifest(backend, palace, collection):
    assert collection.get_stored_embedder_identity() is None
    _add(collection, [("a", "x", {}, E1)])
    collection.set_embedder_identity(EmbedderIdentity(model_name="model-x", dimension=3))
    reopened = backend.get_collection(palace=palace, collection_name="mempalace_drawers")
    assert reopened.get_stored_embedder_identity() == EmbedderIdentity("model-x", 3)


def test_detect_recognizes_only_its_own_palaces(tmp_path, collection, palace):
    assert LanceBackend.detect(palace.local_path)
    assert not LanceBackend.detect(str(tmp_path))
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / MANIFEST_FILENAME).write_text(json.dumps({"format": "other"}))
    assert not LanceBackend.detect(str(foreign))


def test_missing_palace_and_collection_are_reported(backend, tmp_path, palace):
    with pytest.raises(PalaceNotFoundError):
        backend.get_collection(str(tmp_path / "absent"), collection_name="mempalace_drawers")
    os.makedirs(palace.local_path)
    with pytest.raises(CollectionNotInitializedError):
        backend.get_collection(palace=palace, collection_name="mempalace_drawers")


def test_legacy_call_forms_open_the_same_collection(backend, palace, collection):
    _add(collection, [("a", "x", {}, E1)])
    path = palace.local_path
    for col in (
        backend.get_collection(path, collection_name="mempalace_drawers"),
        backend.get_collection(path, "mempalace_drawers"),
        backend.get_collection(palace_path=path, collection_name="mempalace_drawers"),
        backend.get_or_create_collection(path, "mempalace_drawers"),
    ):
        assert col.get(ids=["a"]).ids == ["a"]


def test_read_only_collection_refuses_writes(backend, palace, collection):
    _add(collection, [("a", "x", {}, E1)])
    reader = backend.get_collection(
        palace=palace, collection_name="mempalace_drawers", options={"read_only": True}
    )
    assert reader.count() == 1
    with pytest.raises(BackendError):
        _add(reader, [("b", "y", {}, E2)])
    with pytest.raises(BackendError):
        reader.delete(ids=["a"])
    assert collection.count() == 1


def test_delete_collection_removes_table_and_manifest_entry(backend, palace, collection):
    _add(collection, [("a", "x", {}, E1)])
    backend.delete_collection(palace.local_path, "mempalace_drawers")
    with pytest.raises(CollectionNotInitializedError):
        backend.get_collection(palace=palace, collection_name="mempalace_drawers")


def test_closed_collection_and_backend_refuse_work(backend, palace, collection):
    collection.close()
    with pytest.raises(BackendClosedError):
        collection.count()
    backend.close()
    with pytest.raises(BackendClosedError):
        backend.get_collection(palace=palace, collection_name="mempalace_drawers")


def _write_in_new_process(palace, rows):
    # Each ``mempalace mine`` is a new process with a fresh backend.
    writer = LanceBackend()
    try:
        col = writer.get_collection(palace=palace, collection_name="mempalace_drawers", create=True)
        _add(col, rows)
    finally:
        writer.close()


def _drawers_dir(palace):
    return os.path.join(palace.local_path, "lancedb", "mempalace_drawers.lance")


def test_old_versions_are_pruned_across_processes(palace, monkeypatch):
    # Old versions keep their data files on disk, so a long mine fills the
    # disk unless pruning follows the table's own version across processes.
    monkeypatch.setattr(backend_module, "_COMPACT_EVERY_VERSIONS", 4)
    monkeypatch.setattr(backend_module, "_VERSION_RETENTION", timedelta(0))
    for i in range(40):
        _write_in_new_process(palace, [(f"d{i}", "x", {}, E1)])
    versions = os.listdir(os.path.join(_drawers_dir(palace), "_versions"))
    data_files = os.listdir(os.path.join(_drawers_dir(palace), "data"))
    assert len(versions) < 12, f"{len(versions)} versions kept after 40 writes"
    assert len(data_files) < 12, f"{len(data_files)} data files kept after 40 writes"
    reader = LanceBackend()
    try:
        col = reader.get_collection(palace=palace, collection_name="mempalace_drawers")
        assert sorted(col.get().ids) == sorted(f"d{i}" for i in range(40))
    finally:
        reader.close()


def test_compaction_never_rewrites_a_full_fragment(palace, monkeypatch):
    # Rewriting full fragments makes every compaction copy the whole table.
    monkeypatch.setattr(backend_module, "_COMPACT_EVERY_VERSIONS", 4)
    monkeypatch.setattr(backend_module, "_VERSION_RETENTION", timedelta(0))
    monkeypatch.setattr(backend_module, "_TARGET_ROWS_PER_FRAGMENT", 16)
    _write_in_new_process(palace, [(f"full{i}", "x", {}, E1) for i in range(16)])
    data_dir = os.path.join(_drawers_dir(palace), "data")
    full = set(os.listdir(data_dir))
    for i in range(20):
        _write_in_new_process(palace, [(f"d{i}", "x", {}, E1)])
    assert full <= set(os.listdir(data_dir)), "a full fragment was rewritten"


def test_large_tables_compact_less_often(collection, monkeypatch):
    monkeypatch.setattr(backend_module, "_COMPACT_EVERY_VERSIONS", 2)
    runs = []
    monkeypatch.setattr(collection, "_optimize", lambda table: runs.append(table.version))
    _add(collection, [("seed", "x", {}, E1)])
    runs.clear()
    for i in range(16):
        _add(collection, [(f"small{i}", "x", {}, E1)])
    small = len(runs)
    runs.clear()
    monkeypatch.setattr(backend_module, "_LARGE_TABLE_ROWS", 1)
    for i in range(16):
        _add(collection, [(f"large{i}", "x", {}, E1)])
    assert small == 8
    assert len(runs) == 2
    # Large writes leave many rows outside the indexes, so they do not wait.
    runs.clear()
    monkeypatch.setattr(backend_module, "_MAX_UNINDEXED_ROWS", 0)
    for i in range(16):
        _add(collection, [(f"bulk{i}", "x", {}, E1)])
    assert len(runs) == 8


def test_merge_uses_the_id_index_only_while_it_covers_most_rows(collection, monkeypatch):
    # Sorting many uncovered rows exhausts Lance's memory pool on a big table.
    _add(collection, [(f"d{i}", "x", {}, E1) for i in range(200)])
    collection.run_maintenance("compact")
    table = collection._open_table()
    assert collection._unindexed_rows(table) == 0
    assert collection._merge(table)._use_index
    _add(collection, [(f"e{i}", "x", {}, E1) for i in range(50)])
    assert collection._unindexed_rows(table) == 50
    assert not collection._merge(table)._use_index
    # Either way an existing id is replaced, never duplicated.
    collection.upsert(ids=["d1", "e1"], documents=["y", "y"], embeddings=[E1, E1])
    assert collection.count() == 250
    assert collection.get(ids=["d1", "e1"]).documents == ["y", "y"]


def test_exact_search_scans_scopes_of_middling_size(collection):
    # Reading a tenth of the vectors through an index is slower than a scan.
    _add(
        collection,
        [
            (f"d{i}", "x", {"wing": "tenth" if i % 10 == 0 else "one" if i == 1 else "most"}, E1)
            for i in range(400)
        ],
    )
    table = collection._open_table()
    scans = {w: collection._scan_scope(table, f"wing = '{w}'") for w in ("one", "tenth", "most")}
    assert scans == {"one": False, "tenth": True, "most": False}
    hits = collection.query(query_embeddings=[E1], n_results=400, where={"wing": "tenth"})
    assert len(hits.ids[0]) == 40


def test_compact_maintenance_runs_and_unknown_kinds_are_refused(collection):
    assert collection.run_maintenance("compact").status == "noop"
    for i in range(5):
        _add(collection, [(f"d{i}", "x", {}, E1)])
    result = collection.run_maintenance("compact")
    assert result.status == "ran"
    assert result.stats["fragments_after"] <= result.stats["fragments_before"]
    assert collection.count() == 5
    with pytest.raises(UnsupportedMaintenanceKindError):
        collection.run_maintenance("reindex")


def _indexed(col):
    return {column for index in col._open_table().list_indices() for column in index.columns}


SCALAR_INDEXED = {"id", "source_file", "wing", "room"}


def test_a_table_without_scalar_indexes_gets_them_on_the_next_write(backend, palace, collection):
    # Palaces written by 0.3.0 and earlier have only the full-text index.
    _add(collection, [("a", "x", {"wing": "w"}, E1)])
    table = collection._open_table()
    for index in list(table.list_indices()):
        if set(index.columns) & SCALAR_INDEXED:
            table.drop_index(index.name)
    reopened = backend.get_collection(palace=palace, collection_name="mempalace_drawers")
    assert reopened.get(where={"wing": "w"}).ids == ["a"]
    assert not _indexed(reopened) & SCALAR_INDEXED, "a read built an index"
    _add(reopened, [("b", "x", {"wing": "w"}, E1)])
    assert _indexed(reopened) >= SCALAR_INDEXED


def test_rows_written_after_an_index_was_built_are_found(collection):
    _add(collection, [(f"d{i}", "x", {"wing": "w", "room": "r"}, E1) for i in range(20)])
    collection.run_maintenance("compact")
    _add(collection, [("late", "x", {"wing": "w", "room": "s"}, E2)])
    collection.upsert(ids=["d3"], documents=["y"], metadatas=[{"wing": "v"}], embeddings=[E1])
    collection.delete(ids=["d4"])
    assert collection.count() == 20
    assert collection.get(ids=["late", "d3", "d4"]).ids == ["late", "d3"]
    assert collection.get(where={"wing": "v"}).ids == ["d3"]
    assert "d3" not in collection.get(where={"wing": "w"}).ids
    assert collection.query(query_embeddings=[E2], n_results=1, where={"room": "s"}).ids == [
        ["late"]
    ]


# ----------------------------------------------------------------------
# Approximate search
# ----------------------------------------------------------------------

ANN_ROWS = 600


@pytest.fixture
def small_ann(monkeypatch):
    monkeypatch.setattr(backend_module, "_ANN_MIN_ROWS", ANN_ROWS // 2)


def _ann_rows():
    rng = random.Random(0)
    return [
        (
            f"d{i}",
            "even" if i % 2 == 0 else "odd",
            {"wing": "small" if i % 10 == 0 else "big", "n": i},
            [rng.gauss(0, 1) for _ in range(8)],
        )
        for i in range(ANN_ROWS)
    ]


def _open(backend, palace, **options):
    return backend.get_collection(
        palace=palace, collection_name="mempalace_drawers", create=True, options=options
    )


def _searches(monkeypatch):
    """Records whether each search was allowed to use the vector index."""
    used = []
    decide = backend_module.LanceCollection._use_vector_index

    def spy(self, table, predicate):
        used.append(decide(self, table, predicate))
        return used[-1]

    monkeypatch.setattr(backend_module.LanceCollection, "_use_vector_index", spy)
    return used


def test_exact_is_the_default_and_ignores_an_existing_index(
    backend, palace, small_ann, monkeypatch
):
    monkeypatch.delenv(backend_module.SEARCH_MODE_ENV, raising=False)
    rows = _ann_rows()
    _add(_open(backend, palace, search="approximate"), rows)
    _add(_open(backend, palace, search="approximate"), [("last", "x", {}, [1.0] * 8)])
    exact = _open(backend, palace)
    assert "vector" in _indexed(exact)
    used = _searches(monkeypatch)
    exact.query(query_embeddings=[rows[0][3]], n_results=5)
    assert used == [False]
    assert exact.maintenance_state()["search"] == "exact"


def test_exact_mode_never_builds_a_vector_index(backend, palace, small_ann, monkeypatch):
    monkeypatch.delenv(backend_module.SEARCH_MODE_ENV, raising=False)
    col = _open(backend, palace)
    _add(col, _ann_rows())
    _add(col, [("last", "x", {}, [1.0] * 8)])
    assert "vector" not in _indexed(col)


def test_approximate_search_uses_the_index_only_for_broad_scopes(
    backend, palace, small_ann, monkeypatch
):
    rows = _ann_rows()
    col = _open(backend, palace, search="approximate")
    _add(col, rows)
    # The table was too small to index when the first batch arrived.
    assert "vector" not in _indexed(col)
    target = [5.0] + [0.0] * 7
    _add(col, [("late", "x", {"wing": "big"}, target)])
    assert "vector" in _indexed(col)
    assert col.maintenance_state()["vector_index"] is not None

    exact = _open(backend, palace, search="exact")
    used = _searches(monkeypatch)
    cases = [
        ({}, True),
        ({"where": {"wing": "big"}}, True),
        ({"where": {"wing": "small"}}, False),  # too narrow a scope
    ]
    for scope, expected in cases:
        used.clear()
        got = col.query(query_embeddings=[target], n_results=10, **scope)
        assert used == [expected], scope
        want = exact.query(query_embeddings=[target], n_results=10, **scope)
        # Every partition of so small an index is probed, so results are exact.
        assert got.ids == want.ids
        assert got.distances[0] == pytest.approx(want.distances[0], abs=1e-5)
    # The row written after the index was built is found.
    assert col.query(query_embeddings=[target], n_results=1).ids == [["late"]]


def test_approximate_search_stays_exact_when_python_rechecks_rows(
    backend, palace, small_ann, monkeypatch
):
    rows = _ann_rows()
    col = _open(backend, palace, search="approximate")
    _add(col, rows)
    _add(col, [("late", "x", {"n": -1}, [1.0] * 8)])
    used = _searches(monkeypatch)
    hits = col.query(query_embeddings=[rows[0][3]], n_results=ANN_ROWS, where={"n": {"$gte": 300}})
    assert len(hits.ids[0]) == 300
    hits = col.query(
        query_embeddings=[rows[0][3]], n_results=ANN_ROWS, where_document={"$contains": "even"}
    )
    assert len(hits.ids[0]) == 300
    assert not any(used)


def test_approximate_search_returns_as_many_rows_as_exact(backend, palace, small_ann, monkeypatch):
    # An index search returns only rows from the partitions it probed.
    monkeypatch.setattr(backend_module, "_ANN_NPROBES", 1)
    rows = _ann_rows()
    col = _open(backend, palace, search="approximate")
    _add(col, rows)
    _add(col, [("late", "x", {}, [1.0] * 8)])
    hits = col.query(query_embeddings=[rows[0][3]], n_results=ANN_ROWS + 50)
    assert len(hits.ids[0]) == ANN_ROWS + 1


def test_search_mode_comes_from_options_then_the_environment(backend, palace, monkeypatch):
    monkeypatch.setenv(backend_module.SEARCH_MODE_ENV, "Approximate")
    assert _open(backend, palace)._approximate
    assert not _open(backend, palace, search="exact")._approximate
    monkeypatch.setenv(backend_module.SEARCH_MODE_ENV, "fast")
    with pytest.raises(ValueError, match="search mode"):
        _open(backend, palace)


def test_collection_exposes_its_backend_for_capability_checks(collection):
    # Core decides on lexical search, facets and recency order by reading
    # capabilities through ``collection._backend``.
    assert "supports_lexical_search" in collection._backend.capabilities
