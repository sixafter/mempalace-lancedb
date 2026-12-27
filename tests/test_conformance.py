# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

"""MemPalace's shared backend conformance assertions, run against this backend.

These are the checks MemPalace requires of every storage backend: palaces are
isolated from each other, malformed writes are refused whole, updates never
create records, and where filters select the same rows on every backend.
"""

import pytest
from mempalace.backends import PalaceRef
from mempalace.backends.base import BaseCollection, UnsupportedCapabilityError

from _backend_conformance import (
    assert_partition_isolation,
    assert_update_skips_missing_ids,
    assert_where_filters_conform,
    assert_write_batch_validated,
)
from mempalace_lancedb import LanceBackend


def test_cross_palace_isolation(backend, tmp_path):
    cols = []
    for label in ("alpha", "beta"):
        path = tmp_path / label
        ref = PalaceRef(id=str(path), local_path=str(path))
        cols.append(
            backend.get_collection(palace=ref, collection_name="mempalace_drawers", create=True)
        )
    assert_partition_isolation(backend, cols[0], cols[1])


def test_update_skips_missing_ids(backend, collection):
    assert_update_skips_missing_ids(backend, collection)


def test_default_update_skips_missing_ids(backend, collection, monkeypatch):
    # Core may fall back to the base-class update; it must hold the same contract here.
    monkeypatch.setattr(type(collection), "update", BaseCollection.update)
    assert_update_skips_missing_ids(backend, collection)


def test_where_filters_conform(backend, collection):
    assert_where_filters_conform(backend, collection)


def test_write_batch_validated(backend, collection):
    # add refuses a repeated id, as Chroma does, rather than storing it once.
    assert_write_batch_validated(backend, collection, add_refuses_duplicates=True)


def test_does_not_claim_namespace_isolation():
    # Palaces are isolated by directory; a namespace would be silently ignored.
    assert "supports_namespace_isolation" not in LanceBackend.capabilities


def test_rejects_populated_namespace(backend, tmp_path):
    path = tmp_path / "palace"
    path.mkdir()
    ref = PalaceRef(id=str(path), local_path=str(path), namespace="tenant-a")
    with pytest.raises(UnsupportedCapabilityError):
        backend.get_collection(palace=ref, collection_name="mempalace_drawers", create=True)
