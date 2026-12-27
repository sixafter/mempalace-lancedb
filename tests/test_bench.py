# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

"""Latency of the calls MemPalace makes on every search and every mine."""

import random

import pytest

DIMENSION = 384
ROWS = 5_000


@pytest.fixture
def loaded(collection):
    rng = random.Random(0)
    for start in range(0, ROWS, 500):
        ids = [f"d{i}" for i in range(start, start + 500)]
        collection.add(
            ids=ids,
            documents=[f"drawer {i} about topic {i % 50}" for i in range(start, start + 500)],
            metadatas=[
                {"wing": f"w{i % 10}", "room": f"r{i % 7}", "source_file": f"/f{i}.md"}
                for i in range(start, start + 500)
            ],
            embeddings=[[rng.random() for _ in range(DIMENSION)] for _ in ids],
        )
    return collection, [rng.random() for _ in range(DIMENSION)]


@pytest.mark.benchmark
def test_bench_vector_query(benchmark, loaded):
    col, vector = loaded
    benchmark(col.query, query_embeddings=[vector], n_results=10)


@pytest.mark.benchmark
def test_bench_vector_query_scoped_to_a_wing(benchmark, loaded):
    col, vector = loaded
    benchmark(col.query, query_embeddings=[vector], n_results=10, where={"wing": "w3"})


@pytest.mark.benchmark
def test_bench_lexical_search(benchmark, loaded):
    col, _ = loaded
    benchmark(col.lexical_search, query="topic 7", n_results=10)


@pytest.mark.benchmark
def test_bench_wing_facets(benchmark, loaded):
    col, _ = loaded
    benchmark(col.facet_counts, "wing")


@pytest.mark.benchmark
def test_bench_mined_file_prefetch(benchmark, loaded):
    col, _ = loaded
    benchmark(lambda: list(col.iter_metadata(("source_file",), require_key="source_file")))
