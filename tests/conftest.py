# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

from collections.abc import Iterator

import pytest
from hypothesis import HealthCheck, settings
from mempalace.backends import PalaceRef

from mempalace_lancedb import LanceBackend, LanceCollection

# Every example builds a Lance table on disk, so no per-example deadline.
settings.register_profile(
    "default", max_examples=50, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
settings.register_profile(
    "fuzz", max_examples=1000, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
settings.load_profile("default")


@pytest.fixture
def backend() -> Iterator[LanceBackend]:
    instance = LanceBackend()
    try:
        yield instance
    finally:
        instance.close()


@pytest.fixture
def palace(tmp_path) -> PalaceRef:
    path = str(tmp_path / "palace")
    return PalaceRef(id=path, local_path=path)


@pytest.fixture
def collection(backend: LanceBackend, palace: PalaceRef) -> LanceCollection:
    return backend.get_collection(palace=palace, collection_name="mempalace_drawers", create=True)
