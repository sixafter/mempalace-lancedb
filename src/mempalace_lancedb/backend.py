# Copyright (c) 2026 Six After, Inc
#
# This source code is licensed under the Apache 2.0 License found in the
# LICENSE file in the root directory of this source tree.

"""A MemPalace storage backend that keeps each collection in a LanceDB table.

On-disk layout of a palace directory::

    mempalace_lancedb.json   manifest: format marker, collections, embedder identity
    mempalace_lancedb.lock   advisory lock serializing writers across processes
    lancedb/                 the LanceDB database, one table per collection

A collection exists as soon as the manifest names it. Its table is created on
the first write, because a Lance vector column has a fixed dimension and the
dimension is only known once the first embeddings arrive.

Every value is stored in MemPalace's stored-text form (``prepare_stored_write``)
and decoded on read, so text that cannot be stored verbatim round-trips the
same way it does on the built-in backends. Vector search is exact by default:
``query`` ranks every row that passes the filter by cosine distance. The opt-in
approximate mode answers broad searches of a large table from an IVF_SQ index.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

import lancedb
import pyarrow as pa
import pyarrow.compute as pc
from lancedb.index import FTS, Bitmap, BTree, IvfSq
from mempalace.backends._filters import (
    matches_where,
    matches_where_document,
    validate_where,
)
from mempalace.backends.base import (
    BackendClosedError,
    BackendError,
    BaseBackend,
    BaseCollection,
    CollectionNotInitializedError,
    DimensionMismatchError,
    EmbedderIdentity,
    GetResult,
    HealthStatus,
    LexicalHit,
    LexicalResult,
    MaintenanceResult,
    PalaceNotFoundError,
    PalaceRef,
    QueryResult,
    UnsupportedMaintenanceKindError,
    _IncludeSpec,
    validate_write_batch,
)
from mempalace.lexical import tokenize
from mempalace.stored_text import (
    decode_record,
    decode_value,
    encode_filter,
    index_text,
    prepare_stored_write,
)
from mempalace.timeutil import recency_floor, recency_key

from ._sql import PROMOTED_FIELDS, id_in, quote, translate

MANIFEST_FILENAME = "mempalace_lancedb.json"
LOCK_FILENAME = "mempalace_lancedb.lock"
DATABASE_DIRNAME = "lancedb"
MANIFEST_FORMAT = "mempalace-lancedb"
MANIFEST_VERSION = 1

# LanceDB table names allow these characters only.
_TABLE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

# Upper bound on ids in one ``id IN (...)`` predicate, so a large batch does
# not build an arbitrarily long SQL string.
_ID_CHUNK = 500

# Every write adds a Lance fragment and a table version, and the files of old
# versions stay on disk until they are pruned. A write that moves the table's
# version past a multiple of this interval compacts the table and prunes the
# versions older than the retention window. The version is read from the table
# itself, because a palace is written by many short-lived processes.
_COMPACT_EVERY_VERSIONS = 64

# Compacting also merges the table's indexes, which takes about a second at a
# million rows. A table of at least ``_LARGE_TABLE_ROWS`` therefore compacts
# this many times less often, unless large writes have left more than
# ``_MAX_UNINDEXED_ROWS`` rows outside its indexes.
_LARGE_TABLE_ROWS = 100_000
_LARGE_TABLE_INTERVAL_FACTOR = 4
_MAX_UNINDEXED_ROWS = 20_000

# A merge that uses the ``id`` index also sorts every row the index does not
# cover, which is slower than a plain scan of the ids, and can exhaust Lance's
# memory pool, once those rows exceed about this share of the table.
_MERGE_MAX_UNINDEXED_SHARE = 0.02

# Every writer holds the palace lock, so only a read that started before a
# compaction can still need an old version's files, and reads take seconds.
_VERSION_RETENTION = timedelta(minutes=5)

# Compaction merges only fragments with fewer rows than this, so a full
# fragment is never rewritten. At the size of a drawer this is about 22 MB.
_TARGET_ROWS_PER_FRAGMENT = 8192

# A filtered search that must be re-checked in Python starts by fetching this
# many times ``n_results`` candidates and widens by the same factor until
# enough survive or the candidates run out.
_WIDEN_FACTOR = 4
_MIN_CANDIDATES = 64

# Columns with a scalar index: ``id`` for lookups and merges, the others for the
# filters MemPalace scopes searches with. An index changes speed, never results.
_SCALAR_INDEXES: tuple[tuple[str, Any], ...] = (
    ("id", BTree),
    ("source_file", BTree),
    ("wing", Bitmap),
    ("room", Bitmap),
)

# An exact vector search that finds its rows through a scalar index reads their
# vectors one by one. Between these shares of the table that is up to nine times
# slower than scanning, so the index is not used. Above the upper one Lance
# scans anyway.
_INDEXED_SCOPE_MAX_SHARE = 0.01
_SCANNED_SCOPE_MIN_SHARE = 0.34

# Selects the vector search mode when ``options["search"]`` does not. MemPalace
# core passes no backend options of its own, so this is how its users opt in.
SEARCH_MODE_ENV = "MEMPALACE_LANCE_SEARCH"
_SEARCH_MODES = ("exact", "approximate")

# Below this many rows an exact scan takes about 10 ms or less, so approximate
# mode neither builds nor uses the vector index.
_ANN_MIN_ROWS = 100_000

# The index is used only when the filter keeps at least this share of the table.
# The rows of a narrower scope are often outside the probed partitions: recall
# was about 0.5 for a scope of 7% of the rows, and 0.99 for one of 93%.
_ANN_MIN_SHARE = 0.5

# Partitions searched, and candidates re-ranked by exact distance per result.
# Quantized distances cannot order a cluster of near-identical drawers, so a
# smaller refine factor can miss all of its nearest members.
_ANN_NPROBES = 40
_ANN_REFINE_FACTOR = 30


def _schema(dimension: int) -> pa.Schema:
    """Arrow schema of a collection table whose vectors have ``dimension`` floats."""
    return pa.schema(
        [
            pa.field("id", pa.string(), nullable=False),
            pa.field("document", pa.string()),
            pa.field("metadata", pa.string(), nullable=False),
            pa.field("fts_text", pa.string()),
            *(pa.field(name, pa.string()) for name in PROMOTED_FIELDS),
            pa.field("vector", pa.list_(pa.float32(), dimension), nullable=False),
        ]
    )


def _empty_manifest() -> dict[str, Any]:
    return {"format": MANIFEST_FORMAT, "version": MANIFEST_VERSION, "collections": {}}


def _read_manifest_file(path: str) -> dict[str, Any] | None:
    """The manifest at ``path``, or ``None`` when the file does not exist.

    Raises:
        BackendError: The file exists but is not a manifest written by this backend.
    """
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return None
    if not isinstance(data, dict) or data.get("format") != MANIFEST_FORMAT:
        raise BackendError(f"{path} is not a {MANIFEST_FORMAT} manifest")
    return data


def _decode_row(document: str | None, metadata_json: str | None) -> tuple[str, dict[str, Any]]:
    """A stored row's document and metadata, decoded from the stored-text form."""
    metadata = json.loads(metadata_json) if metadata_json else {}
    document, metadata = decode_record(document or "", metadata)
    return document, metadata or {}


def _search_mode(options: dict[str, Any]) -> str:
    """The vector search mode from ``options``, else the environment, else ``exact``.

    Raises:
        ValueError: The value names no search mode.
    """
    value = options.get("search") or os.environ.get(SEARCH_MODE_ENV) or "exact"
    mode = str(value).strip().lower()
    if mode not in _SEARCH_MODES:
        raise ValueError(f"lance search mode must be one of {_SEARCH_MODES}, got {value!r}")
    return mode


class _Palace:
    """The open state of one palace directory, shared by its collections."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.manifest_path = os.path.join(path, MANIFEST_FILENAME)
        self.database_path = os.path.join(path, DATABASE_DIRNAME)
        self.closed = False
        self._mutex = threading.RLock()
        self._lock_depth = 0
        self._lock_fd: int | None = None
        self._db: Any = None

    def ensure_open(self) -> None:
        """Raise ``BackendClosedError`` once the palace is closed."""
        if self.closed:
            raise BackendClosedError(f"palace {self.path!r} is closed")

    def database(self, *, create: bool) -> Any:
        """The LanceDB connection, or ``None`` when nothing has been written yet.

        Reads never create the database directory. The zero consistency
        interval makes every read see writes committed by other processes.
        """
        with self._mutex:
            if self._db is None:
                if not create and not os.path.isdir(self.database_path):
                    return None
                os.makedirs(self.database_path, exist_ok=True)
                self._db = lancedb.connect(
                    self.database_path, read_consistency_interval=timedelta(0)
                )
            return self._db

    def read_manifest(self) -> dict[str, Any]:
        """The manifest, or an empty one when the palace has none yet."""
        return _read_manifest_file(self.manifest_path) or _empty_manifest()

    def write_manifest(self, manifest: dict[str, Any]) -> None:
        """Replace the manifest atomically, so a reader never sees a partial file."""
        temporary = f"{self.manifest_path}.{os.getpid()}.tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.manifest_path)

    @contextmanager
    def write_lock(self, *, blocking: bool = True) -> Iterator[bool]:
        """Hold the palace's writer lock; yields whether it was acquired.

        The thread mutex orders writers inside this process and makes the
        lock re-entrant; the ``flock`` orders writers across processes, such
        as the MCP server and a ``mempalace mine`` run on the same palace.
        """
        if not self._mutex.acquire(blocking=blocking):
            yield False
            return
        try:
            if self._lock_depth == 0:
                os.makedirs(self.path, exist_ok=True)
                fd = os.open(os.path.join(self.path, LOCK_FILENAME), os.O_RDWR | os.O_CREAT, 0o644)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
                except BlockingIOError:
                    os.close(fd)
                    yield False
                    return
                self._lock_fd = fd
            self._lock_depth += 1
            try:
                yield True
            finally:
                self._lock_depth -= 1
                if self._lock_depth == 0 and self._lock_fd is not None:
                    fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
                    os.close(self._lock_fd)
                    self._lock_fd = None
        finally:
            self._mutex.release()

    def close(self) -> None:
        """Mark the palace closed and drop its database connection."""
        with self._mutex:
            self.closed = True
            self._db = None


class LanceCollection(BaseCollection):
    """One MemPalace collection stored in one LanceDB table."""

    def __init__(
        self,
        palace: _Palace,
        name: str,
        *,
        backend: LanceBackend,
        read_only: bool = False,
        approximate: bool = False,
    ) -> None:
        self._palace = palace
        self._name = name
        # Core reads capabilities through ``collection._backend``.
        self._backend = backend
        self._read_only = read_only
        self._approximate = approximate
        # Whether this handle has seen every index the table should have.
        self._indexes_ready = False
        self._closed = False
        self._table: Any = None

    # ------------------------------------------------------------------
    # Table access
    # ------------------------------------------------------------------

    def _ensure_open(self) -> None:
        if self._closed:
            raise BackendClosedError(f"collection {self._name!r} is closed")
        self._palace.ensure_open()

    def _open_table(self) -> Any:
        """The collection's table, or ``None`` before its first write."""
        self._ensure_open()
        if self._table is None:
            db = self._palace.database(create=False)
            if db is None:
                return None
            try:
                self._table = db.open_table(self._name)
            except ValueError:
                return None
        return self._table

    def _dimension(self, table: Any) -> int:
        """The vector dimension the table was created with."""
        return int(table.schema.field("vector").type.list_size)

    def _writable_table(self, dimension: int) -> Any:
        """The table, created with ``dimension`` when it does not exist yet.

        The caller MUST hold the palace write lock.
        """
        if self._read_only:
            raise BackendError(f"collection {self._name!r} was opened read-only")
        table = self._open_table()
        if table is None:
            db = self._palace.database(create=True)
            table = db.create_table(self._name, schema=_schema(dimension), exist_ok=True)
            if not any(index.index_type == "FTS" for index in table.list_indices()):
                # Stemming and stop-word removal stay off so the index sees the
                # same words MemPalace's own BM25 tokenizer does.
                table.create_index("fts_text", config=FTS(stem=False, remove_stop_words=False))
            self._table = table
        stored = self._dimension(table)
        if stored != dimension:
            raise DimensionMismatchError(
                f"lance collection {self._name!r} expects embedding dimension "
                f"{stored}, got {dimension}"
            )
        self._ensure_indexes(table)
        return table

    @staticmethod
    def _indexed_columns(table: Any) -> set[str]:
        """The columns of ``table`` that have an index."""
        return {column for index in table.list_indices() for column in index.columns}

    def _ensure_indexes(self, table: Any) -> None:
        """Build the indexes the table lacks, such as one an older release created.

        Rows written after an index is built are still found: Lance scans them
        until compaction adds them to the index. The caller MUST hold the palace
        write lock.
        """
        if self._indexes_ready:
            return
        indexed = self._indexed_columns(table)
        for column, config in _SCALAR_INDEXES:
            if column not in indexed:
                table.create_index(column, config=config())
        if self._approximate and "vector" not in indexed:
            if table.count_rows() < _ANN_MIN_ROWS:
                return
            table.create_index("vector", config=IvfSq(distance_type="cosine"))
        self._indexes_ready = True

    @staticmethod
    def _unindexed_rows(table: Any) -> int:
        """Rows the ``id`` index does not cover; every row when there is no index."""
        for index in table.list_indices():
            if list(index.columns) == ["id"]:
                stats = table.index_stats(index.name)
                if stats is not None:
                    return int(stats.num_unindexed_rows)
        return int(table.count_rows())

    def _merge(self, table: Any) -> Any:
        """A merge on ``id`` that uses the index only while it covers most rows."""
        unindexed = self._unindexed_rows(table)
        covered = (
            unindexed <= _MAX_UNINDEXED_ROWS
            and unindexed <= table.count_rows() * _MERGE_MAX_UNINDEXED_SHARE
        )
        return table.merge_insert("id").use_index(covered)

    @staticmethod
    def _optimize(table: Any) -> None:
        """Merge small fragments and prune versions older than the retention window."""
        table.optimize(
            cleanup_older_than=_VERSION_RETENTION,
            compaction_options={"target_rows_per_fragment": _TARGET_ROWS_PER_FRAGMENT},
        )

    def _after_write(self, table: Any, before: int) -> None:
        """Optimize when the write moved the version past a compaction interval.

        ``before`` is the table version just before the write. The caller MUST
        hold the palace write lock.
        """
        after = int(table.version)
        interval = _COMPACT_EVERY_VERSIONS
        if after // interval == before // interval:
            return
        if (
            table.count_rows() >= _LARGE_TABLE_ROWS
            and self._unindexed_rows(table) <= _MAX_UNINDEXED_ROWS
        ):
            interval *= _LARGE_TABLE_INTERVAL_FACTOR
            if after // interval == before // interval:
                return
        self._optimize(table)

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    @staticmethod
    def _scan_arrow(
        table: Any,
        predicate: str | None,
        columns: list[str],
        *,
        limit: int | None = None,
        offset: int | None = None,
    ) -> pa.Table:
        """Rows of ``columns`` matching ``predicate``, read in one call."""
        query = table.search().select(columns).limit(limit)
        if predicate:
            query = query.where(predicate)
        if limit is not None or offset:
            # Successive pages MUST see one row order; an unordered scan may
            # return fragments in a different order on each call.
            query = query.scan_in_order()
        if offset:
            query = query.offset(offset)
        return query.to_arrow()

    @classmethod
    def _scan(
        cls,
        table: Any,
        predicate: str | None,
        columns: list[str],
        *,
        limit: int | None = None,
        offset: int | None = None,
    ) -> list[dict[str, Any]]:
        """``_scan_arrow`` as one dict per row."""
        rows: list[dict[str, Any]] = cls._scan_arrow(
            table, predicate, columns, limit=limit, offset=offset
        ).to_pylist()
        return rows

    @staticmethod
    def _columns(spec: _IncludeSpec, *, document: bool, metadata: bool) -> list[str]:
        """Columns to read for ``spec``, plus any a Python re-check needs."""
        columns = ["id"]
        if spec.documents or document:
            columns.append("document")
        if spec.metadatas or metadata:
            columns.append("metadata")
        if spec.embeddings:
            columns.append("vector")
        return columns

    @staticmethod
    def _shape(raw: dict[str, Any]) -> dict[str, Any]:
        """A raw row as ``id``, decoded ``document`` and ``metadata``, and ``embedding``."""
        document, metadata = _decode_row(raw.get("document"), raw.get("metadata"))
        vector = raw.get("vector")
        return {
            "id": raw["id"],
            "document": document,
            "metadata": metadata,
            "embedding": [float(x) for x in vector] if vector is not None else None,
        }

    def _rows(
        self,
        *,
        where: dict[str, Any] | None = None,
        where_document: dict[str, Any] | None = None,
        spec: _IncludeSpec | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> list[dict[str, Any]]:
        """Rows matching both filters.

        The exact part of ``where`` runs in Lance. Anything else is re-checked in
        Python, and paging is then applied after the re-check.
        """
        validate_where(where)
        validate_where(where_document)
        spec = spec or _IncludeSpec.resolve(None, default_distances=False)
        table = self._open_table()
        if table is None:
            return []
        predicate, exact = translate(where)
        python_where = bool(where) and not exact
        columns = self._columns(
            spec, document=bool(where_document), metadata=python_where or bool(where_document)
        )
        # Paging is pushed into Lance only when no row is dropped afterwards.
        # Lance reads a limit of zero as "no limit", so zero stays in Python.
        push_page = (
            not python_where
            and not where_document
            and (limit is None or limit > 0)
            and (offset is None or offset >= 0)
        )
        raw_rows = self._scan(
            table,
            predicate,
            columns,
            limit=limit if push_page else None,
            offset=offset if push_page else None,
        )
        rows = []
        for raw in raw_rows:
            row = self._shape(raw)
            if python_where and not matches_where(row["metadata"], where):
                continue
            if where_document and not matches_where_document(row["document"], where_document):
                continue
            rows.append(row)
        if not push_page:
            if offset:
                rows = rows[offset:]
            if limit is not None:
                rows = rows[:limit]
        return rows

    def _rows_by_ids(self, table: Any, ids: list[str], columns: list[str]) -> dict[str, Any]:
        """Raw rows for ``ids``, keyed by id; an id that does not exist is absent."""
        unique = list(dict.fromkeys(ids))
        found: dict[str, Any] = {}
        for start in range(0, len(unique), _ID_CHUNK):
            chunk = unique[start : start + _ID_CHUNK]
            for raw in self._scan(table, id_in(chunk), columns):
                found[raw["id"]] = raw
        return found

    @staticmethod
    def _get_result(rows: list[dict[str, Any]], spec: _IncludeSpec) -> GetResult:
        """A ``GetResult`` holding only the fields ``spec`` asks for."""
        return GetResult(
            ids=[row["id"] for row in rows],
            documents=[row["document"] for row in rows] if spec.documents else [],
            metadatas=[row["metadata"] for row in rows] if spec.metadatas else [],
            embeddings=[row["embedding"] for row in rows] if spec.embeddings else None,
        )

    def get(
        self,
        *,
        ids: list[str] | None = None,
        where: dict[str, Any] | None = None,
        where_document: dict[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        include: list[str] | None = None,
    ) -> GetResult:
        """Records by ``ids`` or by filter.

        With ``ids``, records come back in ``ids`` order and missing ids are left
        out. Paging applies after filtering.
        """
        spec = _IncludeSpec.resolve(include, default_distances=False)
        if ids is None:
            rows = self._rows(
                where=where, where_document=where_document, spec=spec, limit=limit, offset=offset
            )
            return self._get_result(rows, spec)

        # A lookup by id reads only those ids and filters them in Python.
        validate_where(where)
        validate_where(where_document)
        table = self._open_table()
        if table is None:
            return GetResult.empty()
        columns = self._columns(spec, document=bool(where_document), metadata=bool(where))
        found = self._rows_by_ids(table, list(ids), columns)
        by_id = {doc_id: self._shape(raw) for doc_id, raw in found.items()}
        rows = [
            by_id[doc_id]
            for doc_id in ids
            if doc_id in by_id
            and matches_where(by_id[doc_id]["metadata"], where)
            and matches_where_document(by_id[doc_id]["document"], where_document)
        ]
        if offset:
            rows = rows[offset:]
        if limit is not None:
            rows = rows[:limit]
        return self._get_result(rows, spec)

    def count(self) -> int:
        """Number of records; 0 before the first write."""
        table = self._open_table()
        return int(table.count_rows()) if table is not None else 0

    def query(
        self,
        *,
        query_texts: list[str] | None = None,
        query_embeddings: list[list[float]] | None = None,
        n_results: int = 10,
        where: dict[str, Any] | None = None,
        where_document: dict[str, Any] | None = None,
        include: list[str] | None = None,
    ) -> QueryResult:
        """Records nearest each query embedding by cosine distance.

        Every row that passes the filters is ranked, unless the collection was
        opened in approximate mode and ``_use_vector_index`` allows the index.
        Distances are exact in both modes.

        Raises:
            ValueError: ``query_texts`` was passed; this backend needs embeddings.
            DimensionMismatchError: A query embedding's dimension differs from the
                table's.
        """
        if query_texts is not None:
            raise ValueError("lance requires query_embeddings; use palace.get_collection wrapper")
        if query_embeddings is None:
            raise ValueError("query requires query_embeddings")
        if not query_embeddings:
            raise ValueError("query input must be a non-empty list")
        validate_where(where)
        validate_where(where_document)
        spec = _IncludeSpec.resolve(include, default_distances=True)
        table = self._open_table()
        n_results = max(0, int(n_results))
        if table is None:
            return QueryResult.empty(len(query_embeddings), spec.embeddings)

        dimension = self._dimension(table)
        predicate, exact = translate(where)
        python_where = bool(where) and not exact
        recheck = python_where or bool(where_document)
        columns = [
            *self._columns(spec, document=bool(where_document), metadata=python_where),
            "_distance",
        ]

        use_index = not recheck and self._use_vector_index(table, predicate)
        if predicate and not use_index and self._scan_scope(table, predicate):
            predicate, _ = translate(where, indexed=False)
        result = QueryResult.empty(0, spec.embeddings)
        for query_vector in query_embeddings:
            vector = [float(x) for x in query_vector]
            if len(vector) != dimension:
                raise DimensionMismatchError(
                    f"lance collection {self._name!r} expects embedding dimension "
                    f"{dimension}, got {len(vector)}"
                )
            hits: list[dict[str, Any]] = []
            if n_results:

                def search(fetch: int, vector: list[float] = vector) -> list[dict[str, Any]]:
                    builder = (
                        table.search(vector, vector_column_name="vector")
                        .distance_type("cosine")
                        .select(columns)
                        .limit(fetch)
                    )
                    if predicate:
                        builder = builder.where(predicate, prefilter=True)
                    raw: list[dict[str, Any]] = []
                    if use_index:
                        probed = builder.nprobes(_ANN_NPROBES).refine_factor(_ANN_REFINE_FACTOR)
                        raw = probed.to_arrow().to_pylist()
                    if len(raw) < fetch:
                        # Exact mode, or the probed partitions held too few rows.
                        raw = builder.bypass_vector_index().to_arrow().to_pylist()
                    return raw

                hits = self._top_hits(search, n_results, recheck, where, where_document)
            result.ids.append([hit["id"] for hit in hits])
            result.documents.append([hit["document"] for hit in hits] if spec.documents else [])
            result.metadatas.append([hit["metadata"] for hit in hits] if spec.metadatas else [])
            result.distances.append(
                [float(hit["_distance"]) for hit in hits] if spec.distances else []
            )
            if spec.embeddings and result.embeddings is not None:
                result.embeddings.append([hit["embedding"] for hit in hits])
        return result

    def _use_vector_index(self, table: Any, predicate: str | None) -> bool:
        """Whether a search scoped by ``predicate`` may use the approximate index."""
        if not self._approximate or "vector" not in self._indexed_columns(table):
            return False
        total = int(table.count_rows())
        if total < _ANN_MIN_ROWS:
            return False
        return predicate is None or table.count_rows(predicate) >= total * _ANN_MIN_SHARE

    def _scan_scope(self, table: Any, predicate: str) -> bool:
        """Whether an exact search finds ``predicate``'s rows faster without an index."""
        if "wing" not in self._indexed_columns(table):
            # Nothing to avoid, and counting the rows would need a scan.
            return False
        share = int(table.count_rows(predicate)) / max(1, int(table.count_rows()))
        return _INDEXED_SCOPE_MAX_SHARE < share < _SCANNED_SCOPE_MIN_SHARE

    def _top_hits(
        self,
        search: Any,
        n_results: int,
        recheck: bool,
        where: dict[str, Any] | None,
        where_document: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        """The first ``n_results`` ranked rows that pass the Python re-check.

        Lance returns rows in rank order, so widening the candidate window
        until enough rows survive gives the same answer as ranking only the
        matching rows.

        Args:
            search: Returns up to the given number of raw rows, best first.
            n_results: Number of hits to return.
            recheck: Whether rows MUST pass ``where`` and ``where_document``
                in Python.
            where: Metadata filter for the re-check.
            where_document: Document filter for the re-check.
        """
        fetch = max(n_results * _WIDEN_FACTOR, _MIN_CANDIDATES) if recheck else n_results
        while True:
            raw_hits = search(fetch)
            hits = []
            for raw in raw_hits:
                hit = {**self._shape(raw), **{k: v for k, v in raw.items() if k.startswith("_")}}
                if recheck and not (
                    matches_where(hit["metadata"], where)
                    and matches_where_document(hit["document"], where_document)
                ):
                    continue
                hits.append(hit)
            if len(hits) >= n_results or len(raw_hits) < fetch:
                return hits[:n_results]
            fetch *= _WIDEN_FACTOR

    def lexical_search(
        self,
        *,
        query: str,
        n_results: int = 10,
        where: dict[str, Any] | None = None,
    ) -> LexicalResult:
        """BM25 keyword search over the full-text index of document text.

        The query is split with MemPalace's tokenizer and tokens shorter than two
        characters are dropped. A record matching any token is a hit.
        """
        validate_where(where)
        tokens = [token for token in tokenize(query) if len(token) >= 2]
        table = self._open_table()
        n_results = max(0, int(n_results))
        if table is None or not tokens or not n_results:
            return LexicalResult(hits=[])
        predicate, exact = translate(where)
        recheck = bool(where) and not exact
        text = " ".join(tokens)

        def search(fetch: int) -> list[dict[str, Any]]:
            builder = (
                table.search(text, query_type="fts", fts_columns="fts_text", operator="OR")
                .select(["id", "document", "metadata", "_score"])
                .limit(fetch)
            )
            if predicate:
                builder = builder.where(predicate, prefilter=True)
            raw: list[dict[str, Any]] = builder.to_arrow().to_pylist()
            return raw

        hits = self._top_hits(search, n_results, recheck, where, None)
        return LexicalResult(
            hits=[
                LexicalHit(
                    id=hit["id"],
                    document=hit["document"],
                    metadata=hit["metadata"],
                    score=float(hit["_score"]),
                )
                for hit in hits
            ]
        )

    def get_recent(
        self,
        *,
        limit: int,
        where: dict[str, Any] | None = None,
        order_field: str = "filed_at",
        include: list[str] | None = None,
    ) -> GetResult:
        """Newest ``limit`` records by the instant in ``order_field``.

        Exact at any size: the order key of every matching row is read, the
        rows that can be among the newest are ordered by instant, and only the
        top ``limit`` of them are fetched in full.
        """
        if limit <= 0:
            return GetResult.empty()
        validate_where(where)
        table = self._open_table()
        if table is None:
            return GetResult.empty()
        predicate, exact = translate(where)
        if exact and order_field in PROMOTED_FIELDS:
            # A promoted column holds string values only, and a value that is
            # missing or not a string sorts last either way.
            rows = self._scan_arrow(table, predicate, ["id", order_field])
            keyed = [
                (raw["id"], recency_key(decode_value(raw[order_field])))
                for raw in self._newest_candidates(rows, order_field, limit).to_pylist()
            ]
        else:
            keyed = [
                (row["id"], recency_key(row["metadata"].get(order_field)))
                for row in self._rows(
                    where=where,
                    spec=_IncludeSpec(documents=False, metadatas=True, distances=False),
                )
            ]
        keyed.sort(key=lambda item: item[1], reverse=True)
        top = [doc_id for doc_id, _ in keyed[:limit]]
        return self.get(ids=top, include=["documents", "metadatas"] if include is None else include)

    @staticmethod
    def _newest_candidates(rows: pa.Table, order_field: str, limit: int) -> pa.Table:
        """``rows`` without those that cannot be among the ``limit`` newest.

        Parsing every timestamp dominates the cost of a large table. The newest
        ``limit`` values by text give a text floor that every newer instant
        meets, whatever its zone. Order is kept, so ties sort as they did.
        """
        if rows.num_rows <= limit:
            return rows
        newest = pc.select_k_unstable(rows, k=limit, sort_keys=[(order_field, "descending")])
        floor = recency_floor(
            decode_value(value) for value in rows[order_field].take(newest).to_pylist()
        )
        if not floor:
            # A missing or unparseable value is in the way; order every row.
            return rows
        values = rows[order_field]
        # A timestamp with leading whitespace parses, but sorts before any digit.
        return rows.filter(pc.or_(pc.greater_equal(values, floor), pc.less(values, "0")))

    def get_all_rows(
        self, where: dict[str, Any] | None = None, include: list[str] | None = None
    ) -> GetResult:
        """Every record matching ``where``, without embeddings."""
        # Embeddings are never part of this result, as in the base contract.
        result = self.get(where=where, include=list(include) if include else ["metadatas"])
        return GetResult(
            ids=result.ids, documents=result.documents, metadatas=result.metadatas, embeddings=None
        )

    def get_all_metadata(self, where: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """The metadata of every record matching ``where``; ``{}`` when it has none."""
        return [meta or {} for meta in self.get(where=where, include=["metadatas"]).metadatas]

    def iter_metadata(
        self,
        keys: Any = None,
        *,
        require_key: str | None = None,
        equals: dict[str, Any] | None = None,
    ) -> Iterator[dict[str, Any] | None]:
        """Stream every drawer's metadata in one pass.

        - With ``keys``, only those keys are yielded, and a drawer holding none
          of them (or only ``None`` values) is skipped.
        - With ``keys=None``, every key is yielded and a drawer without
          metadata yields ``None``.
        - ``require_key`` keeps drawers holding a string value under that key.
        - ``equals`` keeps drawers whose string value under each key equals the
          given string or is one of the given strings.
        """
        key_tuple = tuple(keys) if keys is not None else None
        equals = dict(equals) if equals else {}
        table = self._open_table()
        if table is None:
            return
        clauses = []
        fully_pushed = True
        for key, value in equals.items():
            if isinstance(value, (list, tuple, set, frozenset)) and not value:
                return
            if key in PROMOTED_FIELDS and isinstance(value, str):
                clauses.append(f"{key} = {quote(encode_filter(value))}")
            elif (
                key in PROMOTED_FIELDS
                and isinstance(value, (list, tuple, set, frozenset))
                and all(isinstance(item, str) for item in value)
            ):
                members = ", ".join(quote(encode_filter(item)) for item in dict.fromkeys(value))
                clauses.append(f"{key} IN ({members})")
            else:
                fully_pushed = False

        if fully_pushed and key_tuple == ("source_file",) and require_key == "source_file":
            # The mined-file prefetch: the promoted column alone answers it.
            clauses.append("source_file IS NOT NULL")
            for batch in self._batches(table, " AND ".join(clauses), ["source_file"]):
                for value in batch.column("source_file").to_pylist():
                    yield {"source_file": decode_value(value)}
            return

        predicate = " AND ".join(clauses) or None
        for batch in self._batches(table, predicate, ["metadata"]):
            for raw in batch.column("metadata").to_pylist():
                _, meta = _decode_row("", raw)
                if require_key is not None and not isinstance(meta.get(require_key), str):
                    continue
                if equals and not all(
                    isinstance(meta.get(k), str)
                    and (meta.get(k) == v if isinstance(v, str) else meta.get(k) in v)
                    for k, v in equals.items()
                ):
                    continue
                if key_tuple is not None:
                    # Explicit nulls are kept so a caller can tell an absent
                    # key from a stored null.
                    projected = {k: meta[k] for k in key_tuple if k in meta}
                    if any(v is not None for v in projected.values()):
                        yield projected
                else:
                    yield meta or None

    @staticmethod
    def _batches(table: Any, predicate: str | None, columns: list[str]) -> Iterator[Any]:
        """Rows of ``columns`` matching ``predicate``, as Arrow batches of 1,024 rows."""
        query = table.search().select(columns).limit(None)
        if predicate:
            query = query.where(predicate)
        yield from query.to_batches(1024)

    def facet_counts(
        self,
        field: str,
        where: dict[str, Any] | None = None,
        limit: int = 1000,
    ) -> dict[str, int]:
        """Number of records per value of the metadata key ``field``.

        Values are counted as strings, ordered by count and then value, and at most
        ``limit`` of them are returned.
        """
        validate_where(where)
        counts: Counter[str] = Counter()
        table = self._open_table()
        if table is None:
            return {}
        predicate, exact = translate(where)
        if exact and field in PROMOTED_FIELDS:
            scope = f"({predicate}) AND " if predicate else ""
            stored = self._scan_arrow(table, f"{scope}{field} IS NOT NULL", [field])[field]
            for entry in pc.value_counts(stored).to_pylist():
                counts[str(decode_value(entry["values"]))] += entry["counts"]
            # Non-string values are not promoted; they live in the JSON only.
            for raw in self._scan(table, f"{scope}{field} IS NULL", ["metadata"]):
                value = _decode_row("", raw["metadata"])[1].get(field)
                if value is not None:
                    counts[str(value)] += 1
        else:
            spec = _IncludeSpec(documents=False, metadatas=True, distances=False)
            for row in self._rows(where=where, spec=spec):
                value = row["metadata"].get(field)
                if value is not None:
                    counts[str(value)] += 1
        ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        return dict(ordered[: int(limit)])

    # ------------------------------------------------------------------
    # Writing
    # ------------------------------------------------------------------

    def _batch(
        self,
        dimension: int,
        ids: list[str],
        documents: list[str | None],
        metadatas: list[dict[str, Any]],
        vectors: list[list[float]],
    ) -> pa.Table:
        """An Arrow table of records ready to write, with the promoted columns filled in."""
        columns: dict[str, Any] = {
            "id": ids,
            "document": documents,
            "metadata": [
                json.dumps(meta, ensure_ascii=False, separators=(",", ":")) for meta in metadatas
            ],
            "fts_text": [index_text(doc) if doc is not None else None for doc in documents],
        }
        for name in PROMOTED_FIELDS:
            columns[name] = [
                meta.get(name) if isinstance(meta.get(name), str) else None for meta in metadatas
            ]
        columns["vector"] = vectors
        return pa.table(columns, schema=_schema(dimension))

    @staticmethod
    def _vectors(embeddings: Any) -> tuple[list[list[float]], int]:
        """Embeddings as float lists, and their shared dimension (0 when there are none).

        Raises:
            DimensionMismatchError: The embeddings do not all have one dimension.
        """
        vectors = [[float(x) for x in embedding] for embedding in embeddings]
        dimensions = {len(vector) for vector in vectors}
        if len(dimensions) > 1:
            raise DimensionMismatchError(
                f"lance collection cannot mix embedding dimensions {sorted(dimensions)}"
            )
        return vectors, dimensions.pop() if dimensions else 0

    def _prepare(
        self,
        documents: Any,
        ids: list[str],
        metadatas: list[dict[str, Any]] | None,
        embeddings: Any,
        *,
        unique_ids: bool,
    ) -> tuple[list[str], list[str | None], list[dict[str, Any]], list[list[float]], int]:
        """Validated, stored-form records for a write; a repeated id keeps its last record."""
        validate_write_batch(
            ids,
            unique_ids=unique_ids,
            documents=documents,
            metadatas=metadatas,
            embeddings=embeddings,
        )
        if embeddings is None:
            raise ValueError("lance requires explicit embeddings")
        stored_docs, stored_ids, stored_metas = prepare_stored_write(
            documents, ids, metadatas or [{} for _ in ids]
        )
        docs = list(stored_docs) if stored_docs is not None else [None] * len(stored_ids)
        vectors, dimension = self._vectors(embeddings)
        # A repeated id keeps its last record, as sequential writes would.
        last = {doc_id: index for index, doc_id in enumerate(stored_ids)}
        keep = sorted(last.values())
        return (
            [stored_ids[i] for i in keep],
            [docs[i] for i in keep],
            [stored_metas[i] or {} for i in keep],
            [vectors[i] for i in keep],
            dimension,
        )

    def add(
        self,
        *,
        documents: list[str],
        ids: list[str],
        metadatas: list[dict[str, Any]] | None = None,
        embeddings: list[list[float]] | None = None,
    ) -> None:
        """Insert records; an id that already exists keeps its stored record."""
        self._ensure_open()
        prepared = self._prepare(documents, ids, metadatas, embeddings, unique_ids=True)
        ids_, docs, metas, vectors, dimension = prepared
        if not ids_:
            return
        with self._palace.write_lock():
            table = self._writable_table(dimension)
            batch = self._batch(dimension, ids_, docs, metas, vectors)
            before = int(table.version)
            self._merge(table).when_not_matched_insert_all().execute(batch)
            self._after_write(table, before)

    def upsert(
        self,
        *,
        documents: list[str],
        ids: list[str],
        metadatas: list[dict[str, Any]] | None = None,
        embeddings: list[list[float]] | None = None,
    ) -> None:
        """Insert records, replacing every column of an id that already exists."""
        self._ensure_open()
        prepared = self._prepare(documents, ids, metadatas, embeddings, unique_ids=False)
        ids_, docs, metas, vectors, dimension = prepared
        if not ids_:
            return
        with self._palace.write_lock():
            table = self._writable_table(dimension)
            batch = self._batch(dimension, ids_, docs, metas, vectors)
            before = int(table.version)
            (
                self._merge(table)
                .when_matched_update_all()
                .when_not_matched_insert_all()
                .execute(batch)
            )
            self._after_write(table, before)

    def update(
        self,
        *,
        ids: list[str],
        documents: list[str] | None = None,
        metadatas: list[dict[str, Any]] | None = None,
        embeddings: list[list[float]] | None = None,
    ) -> None:
        """Change existing records; metadata is merged and missing ids are skipped."""
        if documents is None and metadatas is None and embeddings is None:
            raise ValueError("update requires at least one of documents, metadatas, embeddings")
        validate_write_batch(ids, documents=documents, metadatas=metadatas, embeddings=embeddings)
        self._ensure_open()
        stored_docs, stored_ids, stored_metas = prepare_stored_write(documents, ids, metadatas)
        new_vectors = self._vectors(embeddings)[0] if embeddings is not None else None
        # A repeated id keeps its last change, as sequential updates would.
        last = {doc_id: index for index, doc_id in enumerate(stored_ids)}
        with self._palace.write_lock():
            table = self._open_table()
            if table is None:
                return
            dimension = self._dimension(table)
            existing = self._rows_by_ids(
                table, list(last), ["id", "document", "metadata", "vector"]
            )
            out_ids: list[str] = []
            out_docs: list[str | None] = []
            out_metas: list[dict[str, Any]] = []
            out_vectors: list[list[float]] = []
            for doc_id, index in last.items():
                row = existing.get(doc_id)
                if row is None:
                    continue
                meta = json.loads(row["metadata"]) if row["metadata"] else {}
                if stored_metas is not None:
                    meta.update(stored_metas[index] or {})
                vector = new_vectors[index] if new_vectors is not None else row["vector"]
                if len(vector) != dimension:
                    raise DimensionMismatchError(
                        f"lance collection {self._name!r} expects embedding dimension "
                        f"{dimension}, got {len(vector)}"
                    )
                out_ids.append(doc_id)
                out_docs.append(stored_docs[index] if stored_docs is not None else row["document"])
                out_metas.append(meta)
                out_vectors.append([float(x) for x in vector])
            if not out_ids:
                return
            if self._read_only:
                raise BackendError(f"collection {self._name!r} was opened read-only")
            batch = self._batch(dimension, out_ids, out_docs, out_metas, out_vectors)
            before = int(table.version)
            self._merge(table).when_matched_update_all().execute(batch)
            self._after_write(table, before)

    def delete(
        self,
        *,
        ids: list[str] | None = None,
        where: dict[str, Any] | None = None,
    ) -> None:
        """Delete ``ids``, or every record matching ``where`` when ``ids`` is None."""
        self._ensure_open()
        if ids is None:
            spec = _IncludeSpec(documents=False, metadatas=False, distances=False)
            ids = [row["id"] for row in self._rows(where=where, spec=spec)]
        targets = list(dict.fromkeys(ids or []))
        if not targets:
            return
        with self._palace.write_lock():
            if self._read_only:
                raise BackendError(f"collection {self._name!r} was opened read-only")
            table = self._open_table()
            if table is None:
                return
            before = int(table.version)
            for start in range(0, len(targets), _ID_CHUNK):
                table.delete(id_in(targets[start : start + _ID_CHUNK]))
            self._after_write(table, before)

    # ------------------------------------------------------------------
    # Embedder identity
    # ------------------------------------------------------------------

    def get_stored_embedder_identity(self) -> EmbedderIdentity | None:
        """The embedder recorded in the manifest, or ``None`` when none is."""
        self._ensure_open()
        entry = self._palace.read_manifest()["collections"].get(self._name) or {}
        model = entry.get("embedder_model")
        if not model:
            return None
        table = self._open_table()
        dimension = self._dimension(table) if table is not None else 0
        return EmbedderIdentity(model_name=str(model), dimension=dimension)

    def set_embedder_identity(self, identity: EmbedderIdentity | None) -> None:
        """Record the embedder in the manifest; an identity without a model is ignored."""
        if not identity or not identity.model_name:
            return
        self._ensure_open()
        if self._read_only:
            raise BackendError(f"collection {self._name!r} was opened read-only")
        with self._palace.write_lock():
            manifest = self._palace.read_manifest()
            entry = manifest["collections"].setdefault(self._name, {})
            entry["embedder_model"] = str(identity.model_name)
            self._palace.write_manifest(manifest)

    # ------------------------------------------------------------------
    # Lifecycle and maintenance
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Close this collection handle; the palace stays open."""
        self._closed = True
        self._table = None

    def health(self) -> HealthStatus:
        """Unhealthy once this collection or its palace is closed."""
        if self._closed or self._palace.closed:
            return HealthStatus.unhealthy("collection closed")
        return HealthStatus.healthy()

    def maintenance_state(self) -> dict[str, Any]:
        """Row, fragment and byte counts, with the table version as consistency token."""
        table = self._open_table()
        if table is None:
            return {"row_count": 0, "vector_index": None, "consistency_token": {"version": 0}}
        vector_index = next(
            (str(index.index_type) for index in table.list_indices() if "vector" in index.columns),
            None,
        )
        stats = table.stats()
        fragments = stats.get("fragment_stats", {}) if isinstance(stats, dict) else {}
        return {
            "row_count": int(table.count_rows()),
            "search": "approximate" if self._approximate else "exact",
            "vector_index": vector_index,
            "fragments": fragments.get("num_fragments"),
            "small_fragments": fragments.get("num_small_fragments"),
            "total_bytes": stats.get("total_bytes") if isinstance(stats, dict) else None,
            "consistency_token": {"version": int(table.version)},
        }

    def run_maintenance(self, kind: str) -> MaintenanceResult:
        """Run ``compact``: merge small fragments and prune old versions.

        Returns ``already_running`` without waiting when another writer holds the
        palace lock.

        Raises:
            UnsupportedMaintenanceKindError: ``kind`` is not ``compact``.
        """
        if kind not in LanceBackend.maintenance_kinds:
            raise UnsupportedMaintenanceKindError(
                f"lance does not support maintenance kind {kind!r}"
            )
        table = self._open_table()
        if table is None:
            return MaintenanceResult(kind=kind, status="noop")
        with self._palace.write_lock(blocking=False) as acquired:
            if not acquired:
                return MaintenanceResult(kind=kind, status="already_running")
            before = self.maintenance_state()
            self._optimize(table)
            after = self.maintenance_state()
        return MaintenanceResult(
            kind=kind,
            status="ran",
            stats={
                "fragments_before": before.get("fragments"),
                "fragments_after": after.get("fragments"),
                "bytes_before": before.get("total_bytes"),
                "bytes_after": after.get("total_bytes"),
            },
        )


class LanceBackend(BaseBackend):
    """MemPalace backend storing every collection of a palace in LanceDB."""

    name = "lance"
    spec_version = "1.0"
    capabilities = frozenset(
        {
            "requires_explicit_embeddings",
            "supports_embeddings_in",
            "supports_embeddings_passthrough",
            "supports_embeddings_out",
            "supports_metadata_filters",
            "supports_metadata_facets",
            "supports_lexical_search",
            "supports_recency_order",
            "local_mode",
        }
    )
    # Search is exact, so there is no index to analyze or rebuild; compaction
    # merges small fragments and prunes old table versions.
    maintenance_kinds = frozenset({"compact"})

    def __init__(self) -> None:
        self._palaces: dict[str, _Palace] = {}
        self._lock = threading.RLock()
        self._closed = False

    def _palace(self, path: str) -> _Palace:
        """The handle for the palace at ``path``, opened on first use."""
        with self._lock:
            if self._closed:
                raise BackendClosedError("lance backend is closed")
            palace = self._palaces.get(path)
            if palace is None or palace.closed:
                palace = _Palace(path)
                self._palaces[path] = palace
            return palace

    def get_collection(self, *args: Any, **kwargs: Any) -> LanceCollection:
        """Open a collection, adding it to the manifest when ``create`` is true.

        Args:
            *args: A palace path, optionally followed by ``collection_name`` and
                ``create``.
            **kwargs: ``palace`` (a ``PalaceRef``) or ``palace_path``,
                ``collection_name``, ``create``, and ``options``, where
                ``{"read_only": True}`` makes the collection refuse writes and
                ``{"search": "approximate"}`` lets broad searches of a large
                table use an approximate index. Without ``search``, the
                ``MEMPALACE_LANCE_SEARCH`` environment variable decides.

        Returns:
            The collection. Its table is created on the first write.

        Raises:
            PalaceNotFoundError: The palace directory does not exist and ``create``
                is false, or the ``PalaceRef`` has no local path.
            CollectionNotInitializedError: The manifest does not name the
                collection, and it is not being created.
            ValueError: The name is not a valid LanceDB table name, or the
                search mode is unknown.
        """
        palace_ref, collection_name, create, options = self._normalize_args(args, kwargs)
        read_only = bool(options.get("read_only", False))
        approximate = _search_mode(options) == "approximate"
        self.require_namespace_support(palace_ref)
        path = palace_ref.local_path
        if path is None:
            raise PalaceNotFoundError("LanceBackend requires PalaceRef.local_path")
        if not _TABLE_NAME_RE.match(collection_name):
            raise ValueError(
                f"collection name {collection_name!r} must use only letters, digits, '_', '.', '-'"
            )
        if not create and not os.path.isdir(path):
            raise PalaceNotFoundError(path)
        palace = self._palace(path)
        if collection_name not in palace.read_manifest()["collections"]:
            if not create or read_only:
                raise CollectionNotInitializedError(collection_name)
            with palace.write_lock():
                manifest = palace.read_manifest()
                if collection_name not in manifest["collections"]:
                    manifest["collections"][collection_name] = {"embedder_model": None}
                    palace.write_manifest(manifest)
        return LanceCollection(
            palace, collection_name, backend=self, read_only=read_only, approximate=approximate
        )

    @staticmethod
    def _normalize_args(
        args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> tuple[PalaceRef, str, bool, dict[str, Any]]:
        """Accept ``palace=PalaceRef``, a positional path, or ``palace_path=``.

        Core still calls ``get_collection(palace_path, collection_name=...)``.
        """
        if "palace" in kwargs:
            palace = kwargs.pop("palace")
            if not isinstance(palace, PalaceRef):
                raise TypeError("palace= must be a PalaceRef instance")
            path_ref = palace
        elif args:
            path_ref = PalaceRef(id=args[0], local_path=args[0])
            rest = list(args[1:])
            if rest and "collection_name" not in kwargs:
                kwargs["collection_name"] = rest.pop(0)
            if rest:
                kwargs.setdefault("create", rest.pop(0))
            if rest:
                raise TypeError("unexpected arguments to get_collection")
        elif "palace_path" in kwargs:
            path = kwargs.pop("palace_path")
            path_ref = PalaceRef(id=path, local_path=path)
        else:
            raise TypeError("get_collection requires palace= or a positional palace_path")
        collection_name = kwargs.pop("collection_name", None)
        if collection_name is None:
            raise TypeError("collection_name is required")
        create = bool(kwargs.pop("create", False))
        options = dict(kwargs.pop("options", None) or {})
        if kwargs:
            raise TypeError("unexpected arguments to get_collection")
        return path_ref, str(collection_name), create, options

    def create_collection(self, palace_path: str, collection_name: str) -> LanceCollection:
        """Open the collection, creating it when it does not exist."""
        return self.get_collection(palace_path, collection_name, create=True)

    def get_or_create_collection(self, palace_path: str, collection_name: str) -> LanceCollection:
        """Open the collection, creating it when it does not exist."""
        return self.get_collection(palace_path, collection_name, create=True)

    def delete_collection(self, palace_path: str, collection_name: str) -> None:
        """Drop the collection's table and remove it from the manifest.

        Raises:
            CollectionNotInitializedError: The manifest does not name the collection.
        """
        palace = self._palace(palace_path)
        with palace.write_lock():
            manifest = palace.read_manifest()
            if collection_name not in manifest["collections"]:
                raise CollectionNotInitializedError(collection_name)
            db = palace.database(create=False)
            if db is not None:
                db.drop_table(collection_name, ignore_missing=True)
            del manifest["collections"][collection_name]
            palace.write_manifest(manifest)

    def close_palace(self, palace: PalaceRef | str) -> None:
        """Close the palace at ``palace``; its collection handles stop working."""
        path = palace.local_path if isinstance(palace, PalaceRef) else palace
        if path is None:
            return
        with self._lock:
            handle = self._palaces.pop(path, None)
        if handle is not None:
            handle.close()

    def close(self) -> None:
        """Close every open palace; the backend refuses further use."""
        with self._lock:
            handles = list(self._palaces.values())
            self._palaces.clear()
            self._closed = True
        for handle in handles:
            handle.close()

    def health(self, palace: PalaceRef | None = None) -> HealthStatus:
        """Unhealthy when the backend is closed or ``palace`` has no lance manifest."""
        if self._closed:
            return HealthStatus.unhealthy("backend closed")
        if palace and palace.local_path and not self.detect(palace.local_path):
            return HealthStatus.unhealthy("lance manifest not found")
        return HealthStatus.healthy()

    @classmethod
    def detect(cls, path: str) -> bool:
        """Whether ``path`` holds a palace written by this backend."""
        try:
            return _read_manifest_file(os.path.join(path, MANIFEST_FILENAME)) is not None
        except (OSError, ValueError, BackendError):
            return False
