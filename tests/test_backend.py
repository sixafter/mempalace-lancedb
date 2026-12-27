# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

"""Behavior MemPalace depends on that the shared conformance checks do not cover."""

import importlib.metadata
import json
import os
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


def test_collection_exposes_its_backend_for_capability_checks(collection):
    # Core decides on lexical search, facets and recency order by reading
    # capabilities through ``collection._backend``.
    assert "supports_lexical_search" in collection._backend.capabilities
