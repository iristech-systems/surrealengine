# SurrealEngine Changelog

All notable changes to the SurrealEngine project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.1.0] - 2026-11-08

### Added
- **SurrealDB Python SDK 3.0.0 GA Upgrade**: Upgraded `surrealdb` and `surrealdb[embedded]` dependencies from `>=3.0.0b7,<4` to `>=3.0.0,<4` (`surrealdb==3.0.0` GA and `surrealdb-embedded==3.0.0`).
- **Safe SurrealQL Identifier & Record-ID Escaping Helpers (`surrealengine.surrealql`)**:
  - Added and exported `escape_identifier`, `escape_record_id_part`, `escape_record_id`, `escape_record_id_str`, and `resolve_record_target`.
  - Handles hyphenated, digit-leading, reserved-word, backtick-delimited (`` `...` ``), and SurrealDB 3.0.0 angle-bracket-delimited (`⟨...⟩`) identifiers and record IDs without double-escaping, while preserving string-of-digits vs integer ID semantics.
  - Extended `RecordIdUtils.is_valid_record_id` to recognize hyphenated, backtick-delimited, and angle-bracket-delimited table names and record ID parts.
- **ORM Partial Update Statement Builder (`surrealengine.surrealql`)**:
  - Added and exported `build_partial_update_statement` in `surrealengine.surrealql`.
  - Added `partial_update` / `partial_update_sync` across `Document`, `QuerySet`, `QuerySetDescriptor`, and `SchemalessTable` / `SchemalessQuerySet` (supporting `mode="set"|"merge"|"content"|"patch"`, `Expr` expressions, bound parameters, and record targets).
- **First-Class Edge & Graph Helpers**:
  - Added `Expr.to_sql()`, `Expr.in_eq`, `Expr.out_eq`, `Expr.in_in`, `Expr.out_in`, and `Expr.edge_between`.
  - Added `where_in`, `where_out`, `where_edge`, `between`, `edge_exists` / `edge_exists_sync`, and `get_edge` / `get_edge_sync` on `BaseQuerySet`, `QuerySet`, and `QuerySetDescriptor`.
  - Added `RelationDocument.exists_between` / `exists_between_sync`, `RelationDocument.get_between` / `get_between_sync`, `RelationQuerySet.exists` / `exists_sync`, and `SchemalessTable.relation_exists` / `relation_exists_sync`.
  - Added `format_traversal_path`, `QuerySet.traverse_from` / `Document.traverse_from` / `Document.traverse_from_sync`, multi-hop `.out(*targets)` / `.in_(*targets)` / `.both(*targets)`, `.with_traversal(...)` / `.project_traversal(...)`, and `.project_edge(...)`, preserving projected aliases on hydrated `Document` instances.
  - Added `GraphQuery.execute_sync()` for full sync/async parity on `GraphQuery`.
- **Parameterized Raw `WHERE`, Compound `ORDER BY`, Enhanced HNSW/KNN & `DISTINCT`**:
  - Added `.bind(params=None, **kw_params)`, `.where_raw(clause, params=None, **kw_params)`, and `Q.raw(clause, params=None, **kw_params)` with bound parameter forwarding across all sync and async execution paths.
  - Extended `.order_by(field, *more, direction="ASC")` to support compound multi-field ordering (`.order_by("-score", "code")`, `.order_by(("score", "DESC"), ("code", "ASC"))`, and chained `.order_by(...)` calls).
  - Extended `.semantic_search(...)` to support HNSW `ef` (`<|K,EF|>`), explicit metric (`<|K,METRIC|>`), bound vector parameters (`bind_param="qv"` / `"$qv"` / `Expr.var("qv")`), distance projection (`distance_alias="dist"` -> `vector::distance::knn() AS dist`), and `order_by_distance=True`.
  - Added `.distinct_values(*fields)` / `.distinct_values_sync(*fields)` and updated field-level `.distinct(*fields)` to compile to `SELECT <fields> FROM ... GROUP BY <fields>` for SurrealDB 3.0.0 compatibility.
- **Query Result Streaming (`QuerySet.stream()` / `QuerySet.iterator()`)**:
  - Added `.stream(dereference=False, raw=False)` (async generator), `.stream_sync(dereference=False, raw=False)` (sync generator), `.iterator()` / `.iterator_sync()`, and `__aiter__` on `BaseQuerySet`, `QuerySet`, `QuerySetDescriptor`, and `SchemalessQuerySet`.
  - Added `query_builder`, `query_stream`, and `select_stream` on `AsyncSurrealClientWrapper`, `SyncSurrealClientWrapper`, `SurrealEngineAsyncConnection`, and `SurrealEngineSyncConnection`, plus `.rows()`, `.statements()`, `.stream()`, and `__aiter__()` on `_AsyncBuilderProxy` and `__iter__()` on `_SyncBuilderProxy`.
- **`SELECT VALUE`, `FROM ONLY`, `values_list`, & `values` in `QuerySet`**:
  - Added `.select_value(field)` (`SELECT VALUE <field> FROM ...`) and `.from_only(value=True)` (`SELECT ... FROM ONLY <target>`) on `BaseQuerySet`, `QuerySet`, `QuerySetDescriptor`, and `SchemalessQuerySet`.
  - Added `.values_list(*fields, flat=False)` / `.values_list_sync(*fields, flat=False)` and `.values(*fields)` / `.values_sync(*fields)` on `BaseQuerySet`, `QuerySet`, `QuerySetDescriptor`, and `SchemalessQuerySet` (using native `SELECT VALUE` when `len(fields) == 1 and flat=True`).
- **Native SDK 3.0.0 Connection Options & `timeout()` Context Manager**:
  - Added `reconnect`, `auth`, `renew_access`, `streaming`, `version_check`, `ping_interval`, `ping_timeout`, and `sdk_timeout` parameters to `SurrealEngineAsyncConnection`, `SurrealEngineSyncConnection`, `AsyncConnectionPool`, `SyncConnectionPool`, and `create_connection` (preserved across `.clone()`).
  - Added `conn.timeout(seconds)` context manager on connection and client wrapper classes.
- **Buffered Transaction Enhancements**:
  - Upgraded `_BufferedTxnBase` with `compile_with_vars()` using namespaced `$__b{idx}_{key}` variable bindings (matching SDK 3.0.0 `Batch` semantics).
  - Added `relate(from_, edge, to, data=None)` (supporting both eager `relate(a, edge, b, data)` and fluent `.content(data)`), `insert(..., relation=True)`, and explicit `select()` read rejection (`TransactionError`) inside buffered transactions.
- **Showcase Script & Jupyter Notebook**:
  - Added `example_scripts/v2_1_surrealdb_3_0_showcase.py` covering end-to-end v2.1.0 / SurrealDB 3.0.0 GA features in both async and sync modes on embedded `mem://`.
  - Added `notebooks/v2_1_surrealdb_3_0_features.ipynb` mirroring the showcase with detailed explanatory cells and diagrams.

### Changed
- **End-to-End Safe SurrealQL Escaping**: Routed all raw statement builders across `base_query.py`, `query/base.py`, `query/relation.py`, `document.py`, `relation_update.py`, `schemaless.py`, `materialized_view.py`, `graph.py`, `aggregation.py`, `sync_manager.py`, and `transaction.py` through `escape_identifier`, `escape_record_id_str`, and `escape_record_id_part`.
- **`SyncSurrealClientWrapper` SDK 3.0.0 Builder Compatibility**: `select()` and `delete()` builders now execute eagerly on sync connections alongside `query()`, and intermediate builders wrapped by `_SyncBuilderProxy` mark `_launched = True` so `_WarnIfDropped` does not emit spurious `RuntimeWarning`s.
- **`_ASYNC_BUILDER_METHODS` & `ConnectionPoolClient`**: Added `"select"` and `"relate"` to `_ASYNC_BUILDER_METHODS` and added `relate()` and `insert(..., **kwargs)` to `ConnectionPoolClient`.

### Fixed
- **Colon-Containing String Filters vs `ReferenceField` Filters**: Non-record-id fields (`StringField`, etc.) now quote colon-containing strings (`"ns:val-1"`, URLs, timestamps) via `escape_literal(..., allow_record_id_str=False)` instead of misinterpreting them as unquoted record literals, while `ReferenceField` / `RecordIDField` / `RelationField` and `Q` expressions resolve `Document`, `RecordID`, `"table:id"`, and bare IDs into escaped record literals.
- **`SCHEMAFULL` Nested Flexible Arrays & Recursive Field DDL**:
  - Fixed `ListField` and `SetField` wrapping of flexible `DictField` / `EmbeddedField` to emit valid `array<object>` / `set<object>` instead of invalid `array<object FLEXIBLE>`.
  - `Document._make_fielddef` and `Table._build_field_sql` now emit `DEFINE FIELD OVERWRITE <field>.* ON <table> TYPE object FLEXIBLE` (and nested `<field>.*.<sub_field>` definitions) on `SCHEMAFULL` tables so nested objects inside arrays are not stripped by SurrealDB 3.0.0.
  - Fixed `Table._build_field_sql_recursive` to forward `flexible`, `default`, `default_literal`, `computed`, `is_set`, and `reference` onto recursive sub-fields, and fixed `Document._make_fielddef` when inspecting `EmbeddedDocument` classes without `_meta`.
- **Bulk ID Update Fallthrough Bug**: Fixed `QuerySet._update_async` and `QuerySet.update_sync` where bulk ID updates (`get_many([...]).update(...)`) previously fell through and also ran a table-wide `UPDATE`.
- **Buffered Transaction `_plan_create` Record ID Resolution**: Fixed `_plan_create` when `data={"id": "bare_id", ...}` is passed with a table name so it constructs `RecordID(table, id)` instead of treating the bare ID as a table identifier.
- **DDL Subtraction Error on Hyphenated Identifiers (`table.py`, `document.py`)**: `Table._build_table_ddl`, `Table._build_field_sql`, `Table._build_index_sql`, and `Document._create_index_async` / `_create_index_sync` now escape table and index identifiers with `escape_identifier` and wrap reference record types (`record<`org-unit`>`), preventing SurrealDB 3.0 from misinterpreting hyphens as arithmetic subtraction.
- **Idempotent Record-ID Escaping & Coercion (`surrealql.py`, `fields/id.py`, `fields/reference.py`, `document.py`)**: `escape_identifier` and `escape_record_id_str` now idempotently strip outer backticks or angle brackets before re-escaping, avoiding double/triple-backtick corruption (````` `...` `````) when deserialized `RecordID` instances or already-delimited IDs are passed. `RecordIDField.to_db()` and `ReferenceField._coerce_record_id` now strip outer delimiters before constructing `RecordID` objects so the SDK does not create tables with literal backtick names. `Document._save_async` and `_save_sync` coerce string record IDs into clean `RecordID` targets for SDK 3.0 `upsert()` calls.
- **Record-ID Delimiter Sanitization in Serialization & Query Vars (`document.py`, `fields/id.py`, `connection.py`)**: `serialize_http_safe` and `serialize_db_safe` now strip outer delimiters (`⟨...⟩` and ``` `...` ```) from `RecordID` instances across recursive dicts, lists, and document saves, and `RecordIDField.from_db()` normalizes deserialized `RecordID` objects. Furthermore, `SurrealEngineAsyncConnection.query` and `SurrealEngineSyncConnection.query` now sanitize bound `vars` through `serialize_http_safe`. This resolves an intermittent failure where random record IDs starting with digits (which SurrealDB 3.0 renders as `table:⟨0...⟩`) were re-encoded into double-delimited record literals (e.g. `table:`⟨0...⟩``) during ontology edits and action logs, resulting in silent 0-row mutations.
- **Instance-Level `partial_update` and `apply_action` (`document.py`, `expr.py`, `query/base.py`)**: Dual-dispatch descriptor `_DocumentActionMethod` enables `doc.partial_update(...)` and `doc.apply_action(...)` on model instances as well as classes. `Expr.raw()` now accepts bound keyword parameters and merges them into partial updates. `QuerySet._prepare_partial_update_payload` now unpacks `set_fields`, `merge_fields`, `content`, and `patch` kwargs directly.
- **Multi-Hop Traversal from Saved Documents (`document.py`, `query/base.py`)**: `doc.traverse_from(...)` now accepts an optional leading connection argument without treating it as a hop. `QuerySet._append_traversal` now updates `_from_traversal_target` properly when chaining `.out()`/`.in_()`/`.both()` after `traverse_from`, generating `SELECT * FROM <record><path>` instead of conflicting projection aliases.

### Notes (Embedded vs Remote Transport Behavior)
- **All v2.1.0 ORM & SurrealQL features work on embedded (`mem://`, `memory://`, `file://`, `surrealkv://`, `surrealkv+versioned://`)**: Identifier/record-ID escaping, `partial_update` / `apply_action`, edge helpers, multi-hop graph traversal, `where_raw` / `bind`, compound `order_by`, HNSW `ef` + distance projection, `distinct` / `distinct_values`, `SCHEMAFULL` nested flexible arrays (`ListField(DictField())`), `QuerySet.stream()` / `stream_sync()`, `select_value`, `from_only`, `values_list`, `values`, and buffered transactions (`create`, `upsert`, `insert`, `update`, `delete`, `relate`, parameterized `query`) are all verified against embedded `mem://`.
- **`QuerySet.stream()` / `.rows()` on embedded & HTTP vs WebSocket**: The `.stream()` / `.stream_sync()` and `.rows()` APIs work identically across all transports, hydrating one `Document` at a time. Under the hood, true wire-level frame streaming (`query_stream` RPC with server-side stream cancellation on early `break`) is only supported over WebSocket (`ws://` / `wss://`); on embedded (`mem://`, `file://`, `surrealkv://`) and HTTP (`http://`, `https://`), the SDK executes the query in a single buffered RPC call and yields the rows incrementally (`AsyncStreamOps.never_streams`).
- **SDK 3.0.0 connection options & `conn.timeout()` on embedded**: `reconnect`, `auth`, `renew_access`, `streaming`, `version_check`, `ping_interval`, `ping_timeout`, `sdk_timeout`, and `with conn.timeout(seconds):` are accepted without error on all connection schemes so configuration code stays uniform, but are no-ops on embedded connections (whose requests run in-process without a network socket or auth handshake). On `http://` / `https://`, `sdk_timeout`, `version_check`, `auth`, and `renew_access` apply while `streaming`, `ping_interval`, `ping_timeout`, and `reconnect` are WebSocket-only.
- **Interactive vs Buffered Transactions (`select()` read guard)**: Interactive client-side transactions (`begin()` / `commit()` / `cancel()` with `txn_id` and read-your-own-writes) remain WebSocket-only (`ws://` / `wss://`). Embedded and HTTP connections automatically use the buffered write-behind transaction client (`BEGIN TRANSACTION; ... COMMIT TRANSACTION;` on exit), which explicitly raises `TransactionError` if a read (`SELECT` query or `conn.client.select(...)`) is attempted inside the transaction block.
- **SDK methods unsupported on embedded**: `new_session`, `new_transaction`, `begin_transaction`, `sessions`, `attach`, `detach`, `begin`, `commit`, `cancel`, `live`, `live_of`, `kill`, `subscribe_live`, `export`, `export_to`, `import_`, and `health` raise `UnsupportedFeatureError` on embedded connections.

## [2.0.1] - 2026-09-05

### Fixed
- **Pooled `update()` fluent API**: Updating a document through a pooled async connection (`doc.update(...)` / `doc.save()` on an existing record) raised `TypeError: ConnectionPoolClient.update() missing 1 required positional argument: 'data'`. `ConnectionPoolClient.update(id)` now returns an awaitable, pool-backed builder (`_PoolCrudBuilder`) supporting the SDK 3.x fluent clauses `.merge()`, `.content()`, `.replace()`, and `.patch()`, while `update(id, data)` keeps the eager form. The builder borrows and returns a pooled connection around the single round-trip.
- **`Document.get(connection=...)` now honored**: `get()` ignored an explicitly passed `connection`, always resolving the default (async, pooled) connection — which raised `RuntimeError: No default async connection has been set` when only a sync connection existed, and leaked `connection` into the downstream filter. The kwarg is now consumed, routed via `.using(connection)`, and used to decide sync vs async execution. Fixes the related `coroutine 'Document._get_async' was never awaited` warning.
- **Context-aware default connection selection**: Polyglot document methods (`get`, `update`, `resolve_references`, and the `connection or get_active_connection()` fallbacks in `save`/`delete`/relation helpers) now call `get_active_connection(async_mode=None)`, which picks async inside a running event loop and sync outside it, instead of unconditionally preferring the async (pooled) connection.

### Added
- **Transaction helpers exported top-level**: `transaction`, `transaction_sync`, `transactional`, `transactional_sync`, and `supports_native_transactions` are now imported into the package namespace and listed in `__all__` (previously `supports_native_transactions` was not importable from `surrealengine`, and none were in `__all__`).

## [2.0.0] - 2026-09-05

### Added
- **Breaking SurrealDB SDK upgrade**: Dependency raised to `surrealdb>=3.0.0b7,<4` (was `>=2.0.0`). This is a hard cut — no 2.x compatibility shims remain.
- **New `TransactionError`**: Exported from `surrealengine`. Raised when reads occur inside a buffered transaction (embedded/HTTP connections) and for transaction cancellation.
- **Native interactive transactions on WS**: `ws://`/`wss://` connections now support real `begin()`/`commit()`/`cancel()` operations with true isolation, record ids, and read-your-writes semantics.
- **`supports_native_transactions()` helper**: Detects which connection tiers support interactive transactions.
- **`DateTimeField(auto_now_add=..., auto_now=...)`**: Field-level automatic timestamping. `auto_now_add=True` stamps the current UTC time on creation only; `auto_now=True` stamps on every save (including no-change saves). Values are tz-aware UTC and override explicit constructor values; both flags imply `required=False`. Wired into async/sync `save()`/`update()` and both `RelationDocument` paths (`relate()` counts as creation). QuerySet-level `.update()`/`bulk_update()` bypass instances and do not stamp.
- **`TimestampMixin` now delegates to field flags**: `created_at = DateTimeField(auto_now_add=True)`, `updated_at = DateTimeField(auto_now=True)`. Behavior deltas: `updated_at` bumps on every save (previously gated on `has_changed()`) and timestamps are timezone-aware UTC (previously naive `datetime.utcnow()`). Its `clean()` remains as a documented no-op for MRO compatibility with subclasses chaining `super().clean()`.
- **Embedded engine extra**: New `[embedded]` optional dependency required for `mem://`, `file://`, `surrealkv://`, and `surrealkv+versioned://` support (SurrealDB 3.x separates embedded engine from main wheel).

### Changed
- **Query result normalization**: Consolidated 13 duplicate blocks into `_normalize_query_result()` helper across `query/base.py` and `aggregation.py`.
- **Analyzer creation retry**: Simplified `DEFINE ANALYZER` ladder to a single `IF NOT EXISTS` statement.
- **SetField**: Emits `SurrealSet` when available.
- **DateTimeField**: Returns native `datetime` objects directly instead of string-wrapping.
- **Null handling**: Field validation and `escape_literal()` treat `surrealdb.Null` explicitly (vs `None`).
- **Signin payload**: Changed `user`/`pass` to `username`/`password` keys to match SurrealDB 3.x API.
- **WebSocket client**: Unified to `websockets>=14.1` (earlier versions deadlocked on close with undelivered live notifications).
- **RawSurrealConnection**: Removed accelerator fallback; always use `cbor2`. Removed `websockets<14` import shim.
- **Connection schemes**: Added `mem://`, `file://`, `surrealkv://`, `surrealkv+versioned://` as supported protocols.
- **Builder proxy retry**: Fixed async and sync connection wrappers to wrap the entire builder chain (e.g., `update(id).merge(data)`) inside retry protection, not just the terminal `.merge()` call.

### Fixed
- **Async wrapper retry gap**: The sync wrapper's terminal `.merge()` executed outside retry protection; now mirrored for both async and sync.
- **Delete count bugs**: Async `delete()` paths missing `RETURN BEFORE` always returned `0`. Bulk-ID delete over-reported counts for nonexistent IDs (returned optimistic count instead of actual).
- **Buffered transaction document pollution**: Documents inside buffered transactions were polluted with 1.x response envelopes (`result`/`status`/`time` keys). Now returns real record IDs and clean data.
- **Buffered transaction update TypeError**: Updating an existing document inside a buffered transaction raised `TypeError` because the flat `update(table, data)` didn't match SDK 3.x's fluent `update(id).merge(data)`.
- **GROUP BY projection**: `group_by(all=True)` with no explicit field projection now raises `ValueError` instead of a cryptic server error (SurrealDB 3.x rejects `SELECT * ... GROUP ALL`).
- **`create_index` idempotency**: `DEFINE INDEX` now emits `IF NOT EXISTS`, preventing `AlreadyExistsError` when `create_table()` and `create_indexes()` are both called (SurrealDB 3.x rejects duplicate index definitions).
- **`SurrealSet` serialization**: `serialize_http_safe()` now passes `SurrealSet` through as a native SDK type instead of stripping it to a plain list (SurrealDB 3.x distinguishes sets from arrays at the protocol level).
- **RELATE record-id escaping**: `relate()`/`relate_sync()` generated invalid SurrealQL (`table:⟨⟨4abc\⟩⟩`) whenever a record id requires angle-bracket quoting (digit-leading ids — roughly a third of ulids), because the id was round-tripped through `str(RecordID).split(':')` which kept the brackets. All five id-parsing sites (`query/relation.py` ×2, `schemaless.py` ×2, `query/base.py` upsert) now normalize via a shared `to_record_id()` helper (`utils/parsing.py`) that strips bracket wrapping and passes `RecordID` instances through untouched.
- **`SetField` DDL on 3.x**: `DEFINE FIELD` no longer emits `VALUE $value.distinct()` for native `set<...>` types — SurrealDB 3.x removed the `distinct()` method for the set type (native sets deduplicate themselves). Union types (`none | set<...>`) are detected correctly in both `table.py` and `schema.py` DDL builders.
- **LIVE queries through connection pools**: `QuerySet.live()` now clones the dedicated live-subscription connection *before* the capability check, so pooled connections (whose `ConnectionPoolClient` doesn't proxy the live API) work instead of raising `NotImplementedError`.
- **SetField.to_db signature**: Changed return type from `Optional[List[Any]]` to `Optional[Any]` to match SurrealDB 3.x's `SurrealSet` type.
- **DateTimeField wrapper handling**: Removed speculative probing for `Datetime.inner`/`.dt` attributes; now returns native `datetime` objects directly.
- **GeometryField**: Removed speculative `GeometryCollection` import and `to_json()` fallback; now handles `Geometry` objects directly.
- **Field validation**: `value is None or value is Null` for required fields.

### Removed
- **Legacy 2.x shims**: Dead `_raise_on_v3_ddl`, `_V3_ONLY_DDL_PATTERNS`, `websockets<14` import shim, `user`/`pass` signin keys, speculative `Datetime.inner`/`.dt` probing, `Geometry.to_json()` fallback, `GeometryCollection` import.
- **Accelerator fallback**: Removed `accelerator.cbor_dumps` fallback; always use `cbor2`.

### Notes
- **Breaking changes**: This is a major version bump due to the hard dependency cut to SurrealDB 3.x, `TransactionError` on reads inside buffered transactions, and accurate bulk-ID delete counts.
- **Non-breaking**: `FULLTEXT ANALYZER → SEARCH ANALYZER` fallback remains for remote SurrealDB 2.x servers.

## [1.4.0] - 2026-07-11

### Added
- **Standalone Table Management API**: New `Table` class with `FieldDef` and `IndexDef` dataclasses for DDL operations without a Document subclass. Supports polyglot async/sync methods for `create`, `drop`, `exists`, `list`, `add_field`, `remove_field`, `create_index`, `drop_index`, `info`.
- **`parse_connection_string()` public API**: Previously a dead utility, now exported from `surrealengine` and wired into `create_connection()` so users can pass a single URI string (`create_connection("ws://user:pass@host:8000/ns/db")`).
- **`conn.query(sql, vars=None)` shortcut**: Both async and sync connection classes now have a `query()` method delegating to `client.query()`, removing the need for the extra `.client` indirection in the common case.
- **`QuerySet.exists()`**: Polyglot check returning `True`/`False` based on `count() > 0`.
- **`QuerySet.distinct(*fields)`**: Adds `SELECT DISTINCT` support; scoped to specific fields when provided.
- **`ConnectionRegistry` helper methods**: `has_default_async_connection()`, `has_default_sync_connection()` for checking default existence without raising.
- **`QuerySetDescriptor.search_sync()`**: Added missing sync variant for `search()` so sync-only users can call `MyDoc.objects.search_sync("term", "field")`.
- **`QuerySetDescriptor.distinct_sync()`**: Added missing sync variant for `distinct()`.
- **`QuerySetDescriptor.suggest_indexes_sync()`**: Added missing sync variant for `suggest_indexes()`.
- **`Table.create(as_select=…)`**: New `as_select` parameter for defining SurrealDB views (`DEFINE TABLE name [OVERWRITE|IF NOT EXISTS] AS SELECT …`). Supports `overwrite` and `if_not_exists` flags. Fields/indexes/events are skipped for views (schema derived from query).
- **`Document.bulk_update()` / `Document.bulk_delete()`**: Polyglot classmethods on `Document` and `QuerySetDescriptor`, delegating to `qs.get_many(ids).update(**values)` / `qs.get_many(ids).delete()`.
- **`QuerySetDescriptor.bulk_update_sync()` / `bulk_delete_sync()`**: Added missing explicit sync variants for manager-level `bulk_update` / `bulk_delete` operations, matching `bulk_create`/`bulk_create_sync` pattern.
- **`tests/test_aggregation_view_e2e.py`**: 10 end-to-end tests exercising `AggregationPipeline` (group, sort, match, having, group_all, execute), `Table.create(as_select=…)` (with overwrite/if_not_exists), `MaterializedView` (create, execute_raw_query, drop), and the combined pipeline→view→query flow — all against the embedded engine.

### Changed
- **`Document.create_table()` refactored**: Both async and sync implementations now delegate to the standalone `Table.create` / `Table.create_sync` API, eliminating ~400 lines of duplicated DDL code from `document.py`.
- **`QuerySet._bulk_create_async` consolidated**: No longer splits documents into with-ID / without-ID batches. All documents are sent in a single `INSERT INTO … $_data` — SurrealDB accepts `RecordID`-valued `"id"` fields natively in batch content, eliminating individual `client.upsert()` round-trips per explicit-ID document.
- **`QuerySet._update_async` / `update_sync`**: Replaced `UPDATE ((SELECT id FROM …)) SET …` (subquery) with direct `UPDATE table:id1, table:id2, … SET …` when `_bulk_id_selection` is active, eliminating subquery overhead.
- **`MaterializedView` refactored**: `create()`/`create_sync()` now delegate to `Table._build_table_ddl()` for consistent DDL generation; `drop()`/`drop_sync()` delegate to `Table.drop()`; `objects` property caches the dynamic view class to prevent class-redefinition warnings.
- **`register_unnamed_default=True` no longer silently overwrites**: The first unnamed connection becomes the default; subsequent unnamed connections do not replace it unless `make_default=True` is explicitly set. Prevents accidental default replacement in multi-connection scenarios.
- **`get_connection(name)` auto-detection**: `async_mode` now defaults to `None`, searching async registry first, then sync — callers no longer need to know the connection type.
- **`conn.transaction(...)` renamed to `conn.run_in_transaction(...)`**: The old `transaction()` name is kept as a deprecated alias emitting `DeprecationWarning`. This distinguishes it from the module-level `transaction()` context manager (write-behind proxy) which has completely different semantics.
- **`create_connection()` leverages `parse_connection_string()`**: If `url` contains `://` and no explicit namespace/database/auth are given, they are extracted from the URI.
- **`create_connection(auto_connect=True)` for async now raises**: Previously a silent no-op; now raises `RuntimeError` telling the user to `await connection.connect()` or use `async with connection:`.
- **`Document.__init__` strict mode**: Unknown fields now raise `ValidationError` instead of `AttributeError`.
- **Registry conflict detection**: Defining two Document subclasses with the same `collection` name now emits a `RuntimeWarning`.

### Fixed
- **`Document.bulk_create_sync` silently broken**: Was calling `cls.objects(connection).bulk_create_sync(…)` which hit `QuerySetDescriptor.__call__` (returning a list, not a QuerySet). Now constructs `QuerySet(cls, connection)` directly.
- **`Document._bulk_create_async` missing signals and different code path**: Was using `connection.client.insert()` directly without firing `pre_bulk_insert` / `post_bulk_insert` signals, and had different result-normalisation than the sync path. Now delegates to `QuerySet._bulk_create_async` and fires signals consistently.
- **`RelationDocument.create_table()` defaults to SCHEMALESS**: Overrides `Document.create_table()` with `schemafull=False`, because SurrealDB's `RELATE` manages `in`/`out` implicitly and may set CONTENT fields not in the schema definition.
- **`get()` O(N) scan (dereference path)**: `SELECT * FROM {collection} FETCH {fields}` changed to `SELECT * FROM {record_id} FETCH {fields}`, eliminating full-table scans on single-record lookups.
- **`token` not passed to sync connections**: `create_connection()` and `SyncConnectionPool.create_connection()` now pass `token` to `SurrealEngineSyncConnection`, which already handled it in `connect()`.
- **`GeometryField` double `super().__init__`**: Removed duplicate call on consecutive lines.
- **`shortest_path` duplicate assignment**: Removed duplicate `dst_table = "?"` on consecutive lines.
- **Async DDL missing ASSERT constraints**: `_create_table_async` now emits `ASSERT` clauses for `min_length`, `max_length`, `regex_pattern`, `choices` (StringField), `min_value`, `max_value` (NumberField), and ChoiceField values — matching `create_table_sync`.
- **`_enqueue_sync_hook` silent error swallowing**: Changed `except Exception: pass` to `logger.debug(...)`.
- **`CallableRelationship` uncached access**: `RelationshipAccessor.__getattr__` now caches `CallableRelationship` instances per edge name.

### Notes
- The `in_()` method name (trailing underscore) is standard Python convention for reserved-word conflicts; no change needed.
- `mark_clean()` after `__init__` is intentional — matches Django/ORM convention where a newly constructed document is not "dirty".
- Dynamic `__init__` type annotations via metaclass are complex to generate correctly for all inheritance patterns; deferred.

## [1.3.0] - 2026-06-24

### Changed
- **SurrealDB Python SDK 2.0 Upgrade**: Bumped `surrealdb` dependency from `>=1.0.8` to `>=2.0.0`.
  - `AsyncSurreal`/`Surreal` are now factory functions (returns URL-specific connection class) — fully compatible via existing wrapper layer.
  - Reconnection wrappers (`_execute_with_reauth`, `AsyncSurrealClientWrapper`, `SyncSurrealClientWrapper`) now additionally detect `ConnectionUnavailableError` typed error alongside existing keyword matching.
  - Extended `_EMBEDDED_UNSUPPORTED_SDK_METHODS` with `attach`, `detach`, `begin`, `commit`, `cancel` to match SDK 2.0 surface area.
  - Removed overly broad `isinstance(e, SurrealError)` check from reconnection wrappers — was catching `NotFoundError`, `AlreadyExistsError` etc. causing false-positive re-auth attempts. Now only checks `ConnectionUnavailableError`.
- **Python 3.10+ Only**: SDK 2.0 drops Python 3.9; SurrealEngine already requires `>=3.10`.

### Added
- **Polyglot API completeness**: Added 7 missing `_sync` methods to `QuerySetDescriptor` — `search_and_sync`, `search_or_sync`, `with_search_score_sync`, `with_search_highlight_sync`, `version_at_sync`, `version_at_raw_sync`, `semantic_search_sync`.

### Fixed
- **`order_by_knn` ORDER BY direction**: Changed `ASC` → `DESC` for similarity metrics (cosine, jaccard, pearson) — higher similarity = closer match, so sort descending.
- **`upsert_sync` import bug**: `ValueError` was imported from `.exceptions` instead of using the builtin; `DoesNotExist` was imported from `.exceptions` with wrong relative path (`from .exceptions` → `from ..exceptions`).
- **`bulk_create_sync` result parsing**: Embedded engine returns flat `list[dict]` — code was iterating `result[0]` which is a dict, yielding 3 keys instead of 2 rows. Now normalises flat vs nested results.
- **`delete_sync` count always 0**: Added `RETURN BEFORE` to fallback DELETE query so the number of deleted documents is returned instead of an empty result.
- **`SyncSurrealClientWrapper.query` result normalisation**: Added automatic normalisation of flat `list[dict]` (embedded) to `list[list[dict]]` (remote format) so all `_sync` methods handle both engines transparently.
- **`SyncManager.ensure_metadata_tables()` sync client compat**: DDL queries on sync connections return `None` which isn't awaitable. Now checks `is_async()` before deciding to `await`.
- **DateTimeField/DurationField serialization crash**: `to_db()` methods were returning SDK `Datetime`/`Duration` objects which SDK 2.0's CBOR encoder cannot serialize, causing `CancelledError`+`KeyError` in `async_ws.py:_send`. Now return SurrealQL literal strings (`d'...'` / `2h30m`) instead.
- **DurationField.validate() returning wrong type**: Was returning SDK `Duration` objects instead of `datetime.timedelta`. Now correctly returns `timedelta` by extracting nanoseconds from `Duration.elapsed`.
- **DurationField.__init__ duplicate call**: Removed duplicate `super().__init__(**kwargs)`.
- **DurationField unguarded import**: All `from surrealdb import Duration` imports now wrapped in `try/except ImportError` with `None` fallback.
- **DateTimeField.to_db()**: Removed unused `Datetime` SDK import; always returns `d'...'` literal strings.

### Notes
- Native SDK sessions (`new_session()`) and client-side transactions (`begin()`/`commit()`/`cancel()`) are now available on WebSocket connections. The existing write-behind transaction proxy (`transaction.py`) remains the default; SDK-native session support is planned for a future release.
- `order_by_knn` was rewritten to use `vector::similarity::cosine(...)` projection + `ORDER BY _knn_sim ASC` + `LIMIT k`, which works correctly on both SurrealDB 2.x and 3.x. The old `<|k,m|>` ORDER BY syntax returned `True` on 3.x.
- `Document.create_index(search=True, analyzer=...)` error handling hardened with typed `isinstance` checks for `AlreadyExistsError`/`NotFoundError` with keyword fallback for SDK 1.x compatibility.

## [1.2.1] - 2026-05-16

### Fixed
- **Replay/Checkpoint Runtime Compatibility**: Hardened checkpoint persistence/loading across response envelopes and fallback query forms, including strict datetime handling for metadata writes.
- **Replay Changefeed Parsing**: Added support for native changefeed entry shapes (`update` / `delete` / `create`) so replay applies events and advances checkpoints reliably.
- **FTS Runtime Portability**: Updated `search_and(...)` / `search_or(...)` to use portable `@@` boolean composition instead of `@AND@` / `@OR@` parser-dependent forms.
- **Default Analyzer Bootstrap**: Improved full-text index creation behavior when default analyzers are missing in embedded/runtime variants.

### Improved
- **Notebook Reliability**: Updated v1.2 notebooks with deterministic seeding, explicit expected outcomes, and clear pass/fail checks for routing, context scoping, replay, and search flows.
- **LIVE Validation Utility**: Added `scripts/live_reliability_smoke.py` for repeatable non-notebook LIVE reliability smoke/soak verification.

### Notes
- `1.2.0` should be treated as superseded by `1.2.1` for runtime stability.

## [1.2.0] - 2026-04-03

### Added
- **SyncManager Foundations**: Added `SyncManager`, `SyncConfig`, `SyncStatus`, `SyncPolicy`, `SyncMode`, `FreshnessMode`, and `create_sync_manager(...)` to support remote/local read routing.
- **Freshness Routing API**: Added queryset/manager `freshness("stale_ok" | "realtime" | "auto")` support, applied to polyglot read paths.
- **Context-Scoped Routing**: Added `using_sync_manager(...)` and `get_active_sync_manager()` for request/task-scoped sync manager selection.
- **LIVE Reliability Primitives**: Added subscription ownership/state primitives (`LiveSubscription`) and backpressure enum (`BackpressurePolicy`) in the SyncManager layer.
- **Replay + Checkpoint Helpers**: Added `ensure_metadata_tables()`, `save_checkpoint()`, `load_checkpoint()`, and `replay_table_changes()` to support reconnect catch-up workflows.
- **Notebook Coverage Expansion**: Added release notebooks for SyncManager routing, context scoping, LIVE reliability patterns, replay recovery, and search ergonomics.

### Changed
- **Dedicated LIVE Connection Safety**: Connection cloning now avoids accidental default-connection replacement for dedicated LIVE workloads.
- **LIVE Queue Lifecycle**: Added bounded queue support and cleanup-safe subscriber detach behavior to reduce leak risk in long-running runtimes.
- **`show_changes` Hardening**: Strengthened table/since validation for safer query construction.

### Fixed
- **Count Parsing Correctness**: Fixed `count()` handling to return parsed count values rather than inferred list lengths.
- **Graph Traversal Clone State**: Preserved traversal targeting state in queryset clones to keep graph chaining behavior stable.

### Notes
- Embedded SDK limitations remain explicit: `new_session()`, `new_transaction()`, `live()`, and `subscribe_live()` are not supported for embedded URLs (`mem://`, `file://`, `surrealkv://`).
- `ReferenceField` delete-policy DDL remains runtime capability-gated (record references feature support depends on SurrealDB runtime flags/version).

## [1.1.0] - 2026-04-03

### Added
- **Reference Delete Policies**: `ReferenceField` now supports native reference policy generation for schema DDL with `on_delete="IGNORE|UNSET|CASCADE|REJECT|THEN"` and `on_delete_then="..."`, emitting `REFERENCE ON DELETE ...` clauses (requires SurrealDB runtime support for record references; in current releases this is gated behind 2.x experimental capability settings).
- **Temporal Query API**: Added queryset-level `version_at(...)` and `version_at_raw(...)` helpers to generate SurrealQL `VERSION` clauses for temporal reads.
- **Changefeed Replay Helper**: Added `show_changes(table, since, limit)` on both async and sync connection classes for `SHOW CHANGES FOR TABLE ... SINCE ...` workflows.
- **FTS Additive Helpers**: Added `search_and(...)`, `search_or(...)`, `with_search_score(...)`, and `with_search_highlight(...)` for richer full-text query ergonomics.
- **1.x Release Notebook**: Added `notebooks/v1_x_surrealkv_features.ipynb` demonstrating SurrealKV-backed 1.x features and usage patterns.

### Changed
- **Timeout Ergonomics**: `timeout(...)` now accepts `str`, `datetime.timedelta`, and SDK `Duration`, normalizing to SurrealQL duration literals.
- **Schema Generation**: Unified `REFERENCE` clause generation across async/sync schema paths using field-level clause builders.
- **QuerySet Cloning**: Fixed cloning to preserve internal query state (`_with_index`, omit/timeouts/explain/version flags, and other builder state) consistently.

### Fixed
- **Clone State Bug**: Corrected `BaseQuerySet._clone()` to avoid assigning method references into state (`with_index`) and to copy full query builder configuration safely.

## [1.0.1] - 2026-03-31

### Fixed
- **ReferenceField `option<record>` Writes**: Fixed `ReferenceField` serialization paths to preserve native `RecordID` values for optional record fields, preventing database-side type errors like `expected a option<record>` during creates/updates in real apps.
- **Forward-Reference Coercion**: Improved `ReferenceField` handling for unresolved/forward-ref document types by coercing record-id-like values more reliably.
- **Save Failure Visibility**: `Document.save()` now raises `DocumentNotSavedError` when the database returns a non-document payload (e.g. error string), preventing silent unsaved instances that later fail in relation creation.

### Added
- **Regression Coverage**: Added tests for reference coercion and save-guard behavior to prevent recurrence.

## [1.0.0] - 2026-03-29

### Breaking Changes
- None.

### Behavior Changes
- **Early Validation for Vector Queries**: Vector query paths now validate dimension and metric metadata more strictly. Some invalid queries that previously reached the database may now fail earlier with actionable `ValueError` messages.
- **Preferred Vector Query Path**: `semantic_search(...)` is now the recommended API for vector retrieval in docs and examples.

### Added
- **Ergonomic Vector Query API**: Added `QuerySet.semantic_search(field=..., vector=..., k=..., metric=...)` and manager passthrough on `Document.objects`, enabling fluent semantic retrieval without writing raw SurrealQL.
- **KNN Filter Operator Support**: Added `__knn` query operator support (`embedding__knn=(vector, k)` and `embedding__knn=(vector, k, metric)`) in `BaseQuerySet.filter()`.
- **FTS Filter Aliases**: Added ergonomic `__search` / `__match` filter operators that compile directly to SurrealQL `@@` full-text syntax.
- **Vector Query Validation**: Added vector dimension validation against `VectorField(dimension=...)` and metric normalization/validation for documented SurrealQL distance metrics.
- **Metric Inference from Schema Metadata**: Added metric inference from `Meta.indexes` vector index metadata (`dist`) with explicit errors for missing or ambiguous metric definitions.
- **Vector Query Test Coverage**: Added unit and integration tests for semantic search query generation and runtime execution on `memory://`.

### Changed
- **README Examples**: Updated vector-search examples to prefer `semantic_search(...)` while keeping `__knn` syntax documented as legacy-compatible.
- **SurrealQL Alignment**: Vector query generation now follows documented SurrealQL KNN operator syntax: `field <|K,DISTANCE_METRIC|> [vector]`.
- **QuerySet Manager Parity**: Expanded `Document.objects` passthrough coverage for missing `QuerySet` methods (`create`, `explain`, sync Arrow/Polars helpers, and query-builder chain helpers like `omit`, `timeout`, `tempfiles`, `with_explain`).

### Fixed
- **WebSocket Import Compatibility**: `RawSurrealConnection` now prefers non-deprecated websockets client import paths for newer websockets versions, while keeping fallback compatibility for older releases.

### Deprecation Policy
- `__knn` filter syntax remains supported throughout the 1.x line.
- `semantic_search(...)` is the preferred long-term ergonomic API and will continue to receive new vector-query enhancements first.

## [0.9.991] - 2026-03-23

### Fixed
- **RecordID Serialization**: Fixed a bug in `bulk_relate` and `bulk_relate_sync` where `RecordID` objects in relation edges or extra fields were incorrectly serialized as quoted strings. They are now correctly resolved and serialized as unquoted record references (e.g., `table:id`), ensuring compatibility with different SDK versions and SurrealDB record types.

## [0.9.99] - 2026-03-21

### Added
- **Python 3.13 Support**: Added official support for Python 3.13.
- **Rust Dependencies**: Upgraded `pyo3` to `0.23.0`, `arrow` to `54.0.0`, and `pyo3-arrow` to `0.17.0` for Python 3.13 ABI compatibility.

### Fixed
- **Serialization**: Fixed critical issues with `RecordID` and `datetime` serialization across synchronous operations (`bulk_create_sync`, `upsert_sync`), as well as Schemaless query sets and Transactions, by moving away from raw `json.dumps()` string formatting to native driver parameters (`$batch`) and `escape_literal()` utility.

## [0.9.98] - 2026-03-18

### Fixed
- **Record Traversal Hydration**: Fixed `.traverse()` method not properly returning flat object lists when queried via `filter()`. It now safely flattens `traversed` lists even when models aren't passed as arguments.
- **Rel Accessor Generates '?'**: Fixed a bug where `.rel.edge_name(TargetModel)` generated queries containing `?` placeholders (e.g. `->has_contact->?`) instead of resolving the actual document collection name. The internal `CallableRelationship` interceptor now correctly composes queries reusing `.out()`.

## [0.9.97] - 2026-03-18

### Fixed
- **Graph Traversal `FROM` Clause**: Fixed a bug where `.out()` or `.in_()` graph traversals would incorrectly overwrite the `FROM` table with the target model's table name, resulting in generated queries matching nothing. The query builder now correctly tracks the original `_base_table`.

## [0.9.96] - 2026-03-17

### Fixed
- **Query Builder Translators**: Fixed `__in` and `__nin` operators generating invalid SurrealQL (`INSIDE` and `NOT INSIDE`). They are now correctly translated to `IN` and `NOT IN` respectively across the codebase, fixing `RuntimeError: Parse error` on queries containing these operators.


## [0.9.95] - 2026-03-11

### Fixed
- **`ListField` serialization for numeric arrays**: `ListField.to_db()` now always returns a plain `list` instead of passing a `TrackedList` subclass to the SDK serializer. This prevents the SurrealDB SDK's CBOR/JSON encoder from silently discarding float (and other primitive) values when it performs a strict `type(x) is list` check, which caused `[0.1, -0.2, ...]` to be written as `[]`.
- **`ListField` DDL type precision**: Added `item_type` kwarg to `ListField` (and the inherited `SetField`) that accepts Python primitive types (`float`, `int`, `str`, `bool`) and auto-creates the corresponding Field instance. This means `ListField(item_type=float)` now generates `DEFINE FIELD … TYPE option<array<float>>` instead of the lossy `option<array>`, which is required for HNSW vector indexes.
- **`ConnectionPoolClient.query()` params support**: The pool-level `query()` method now accepts an optional `params` dict (e.g. `{"vec": [0.1, 0.2, ...]}`). Params are sanitized via `serialize_http_safe` before being forwarded to the SDK, ensuring `TrackedList` and datetime wrappers are converted to plain Python types before CBOR/JSON encoding.
- **`create_events()` polyglot**: Was declared as a bare `async def`, breaking the polyglot contract. Renamed internal implementation to `_create_events_async()` and added a proper polyglot dispatcher that routes to `create_events_sync()` or `_create_events_async()` based on the active connection type.
- **`create_relation()` polyglot** (`RelationDocument`): Same pattern — renamed async body to `_create_relation_async()` and added polyglot `create_relation()` wrapper. Sync users no longer need to call `create_relation_sync()` explicitly.
- **`bulk_relate()` polyglot** (`RelationDocument`): Same fix — new `bulk_relate()` dispatcher routes to `bulk_relate_sync()` or `_bulk_relate_async()` automatically.
- **`find_by_in_document()` polyglot** (`RelationDocument`): Added missing polyglot wrapper for the singular variant. Previously only `find_by_in_document_sync()` existed; the plural `find_by_in_documents()` worked correctly but the singular had no polyglot entry point.
- **`resolve_out_sync()` dead code removed**: A duplicate registry-lookup block unreachable after a `return` statement has been removed.
- **`find_by_in_document()` normalization**: Both the polyglot and sync variants now normalize `in_doc` to a plain ID value before building the filter, matching the behaviour of `find_by_in_documents()`. Passing a `Document` instance, a `RecordID`, or a `dict` with an `id` key all work correctly now instead of embedding the raw object in the query.

## [0.9.91] - 2026-03-02

### Added
- **Polymorphic `LiveEvent` Access**: The `LiveEvent` dataclass yielded by `live()` and `subscribe_to_live()` now includes a `.document` attribute containing the instantiated model document. This allows consumers to seamlessly share the same event-handling loop for both `ReactiveChange` (from `reactive().watch()`) and `LiveEvent`.
- **Automatic Re-Authentication & Reconnection**: Implemented intelligent wrappers (`AsyncSurrealClientWrapper` and `SyncSurrealClientWrapper`) that intercept and seamlessly handle connection drops (causing `NoneType` faults) and token timeouts. Disconnected or expired pooled and unpooled sessions will automatically reconnect and re-authenticate without surfacing errors to the user app, enabling robust long-running web sessions.

## [0.9.90] - 2026-02-27

### Added
- **WebSocket Re-Authentication**: Added `authenticate(token)` methods to `ConnectionPoolClient`, `SurrealEngineAsyncConnection`, and `SurrealEngineSyncConnection`. This resolves an issue where long-lived WebSocket connections would fail to re-authenticate when their initial session expired, aligning with SurrealDB 3.0's independent token and session duration lifecycles.

## [0.9.89] - 2026-02-26

### Added
- **Enhanced Connection Pool**: Added `upsert` and `merge` methods to `ConnectionPoolClient` for parity with the SurrealDB SDK.
- **Flexible Field Support**: Introduced a `flexible` parameter for `DictField` and `EmbeddedField`. `DictField` now defaults to `flexible=True` (generating `object FLEXIBLE`), while `EmbeddedField` defaults to `False`.

### Fixed
- **Consistent Bidirectional Hydration**: Updated `Document.get()` and `resolve_references()` (both sync and async variants) to include `IncomingReferenceField` in `FETCH` clauses. This ensures consistent hydration of bidirectional relations across all methods, matching `refresh()`.
- **Robust Save Error Handling**: Enhanced `Document.save()` and `save_sync()` to verify database results. Operations now raise `DocumentNotSavedError` if they fail to produce a result (e.g., due to `RecordID` table name mismatch), preventing silent save failures.
- **Debug Print Cleanup**: Removed internal debug `print()` statements from core logic while preserving demonstration prints within docstrings and examples.

## [0.9.85] - 2026-02-25

### Added
- **Polyglot API Refactoring**: Refactored core query methods (`paginate`, `update`, `join`, `to_arrow`, `to_polars`, `first`, `get`, `count`) and `QuerySetDescriptor` to automatically adapt to the connection context (Sync vs Async).
- **Field Exports**: Exposed `PointField`, `BytesField`, `RegexField`, `UUIDField`, and `TableField` at the top-level `surrealengine` package.

### Fixed
- **SurrealDB 3.0 Schema Generation**: 
  - Corrected `COMPUTED` field syntax order (`TYPE` clause now correctly precedes `COMPUTED`).
  - Fixed double `option<>` wrapping (e.g., `option<option<string>>`) by centralizing nullability logic in `_get_field_type_for_surreal`.
  - Enforced `TYPE object FLEXIBLE` syntax for `DictField` compatibility with SurrealDB 3.0.
  - Switched `DecimalField` to use the native `decimal` type.
  - Switched `SetField` to use the native `set` type, removing redundant `VALUE $value.distinct()` clauses.
- **Connection Resolution**: Improved `get_active_connection` to prefer synchronous connections in synchronous environments, preventing accidental coroutine returns when both connection types are registered.
- **Arrow/Polars Serialization**: Normalise `RecordID` objects to strings in `to_arrow` to prevent serialization errors in PyArrow and Polars.

## [0.9.8] - 2026-02-22

### Added
- **`RelationDocument.bulk_relate(edges)` / `bulk_relate_sync(edges)` Rewrite**: Completely rewrote the connection handling to bypass the SurrealDB SDK and construct raw `INSERT RELATION INTO` statements. This fixes a silent failure issue where thousands of edges were dropped when parsing `_data` payload dictionaries, and edges are now created exactly as requested.
- **Live Queries (`live()`, `start_live()`, `subscribe_to_live()`)**: Added full live query support to `Document.objects` via the `surrealdb` WebSocket client.
  - `Document.objects.live(where=..., action=...)` returns a continuous async stream of `LiveEvent` objects, supporting easy client-side masking.
  - `Document.objects.start_live()` returns a UUID for a broadcast, and `Document.objects.subscribe_to_live(uuid)` allows unlimited async fan-out consumers on the same WebSocket without spawning additional database subscriptions.
- **`DEFINE SEQUENCE` support via `Meta`**: Any `Document` model can now declare `Meta.sequence = "seq_name"` (along with optional `Meta.sequence_start` and `Meta.sequence_batch`) to automatically emit `DEFINE SEQUENCE IF NOT EXISTS …` when `create_table()` is called. The sequence is then available for use in `save()` via `sequence::nextval("seq_name")`.
- **`IncomingReferenceField` Auto-Hydration**: `refresh()` (async and sync) now automatically detects `IncomingReferenceField` fields on a model and issues a `SELECT * FROM <id> FETCH <fields>` query instead of a plain `client.select()`. This hydrates computed `<~table` reference arrays into fully-typed ORM objects rather than raw `RecordID` values.
- **`RelationDocument` Correct Table Type**: `create_table()` / `create_table_sync()` now emits `DEFINE TABLE <name> TYPE RELATION` for `RelationDocument` subclasses, matching SurrealDB 3.x requirements. Previously it emitted `TYPE NORMAL`, which caused RELATE operations to fail.

### Fixed
- **`ReferenceField` Forward Reference Resolution**: Added `_resolve_document_type()` helper to `ReferenceField` that performs a **live recursive scan** of `Document.__subclasses__()` at call time (instead of a stale cached registry). This means string forward references like `ReferenceField('User')` now resolve correctly even when the target class is defined later in the same session (e.g. in notebooks). Fixes `TypeError` in `validate()`, `to_db()`, and `from_db()`.
- **`IncomingReferenceField.from_db()` ORM Deserialization**: When `FETCH` returns full record dicts, items are now deserialized into proper ORM instances using the live subclass scan. Previously they were silently returned as raw dicts due to a registry-key mismatch (`"Tag"` vs `"tag"`) and stale cache timing.
- **`RELATE` ID Parsing**: `relate()` and `relate_sync()` now correctly extract and return the relation `RecordID` from the raw SDK response, including error handling for SDK-level exceptions.

## [0.9.7] - 2026-02-22

### Added
- **Top-Level Exports**: Exported `IncomingReferenceField` and `ComputedField` from the `surrealengine` root namespace.

### Fixed
- **Logging Cleanup**: Removed stray console print statements left in query compilation routines.
- **Search Index Parse Error**: `Document.create_indexes()` now properly defaults to `ANALYZER ascii` when declaring a `SEARCH` index without an explicit analyzer, fixing a SurrealQL `Parse error`.

## [0.9.6] - 2026-02-21

### Added
- **Auto-Cloning Connection Pool**: `QuerySet.live()` and `ReactiveQuerySet.sync()` now automatically spawn a dedicated cloned WebSocket connection, preventing streaming data from blocking the primary connection pool multiplexer.
- **Query Ergonomics**:
  - **Upsert**: Added `.upsert()` method to `QuerySet` mapping directly to `UPSERT` statements for atomic updates.
  - **Search**: Added `.search()` method generating valid `@@` syntax for `FULLTEXT` indexes.
  - **Get Fallback**: Enhanced `.get()` with `allow_none=True` parameter to optionally return `None` instead of raising a `DoesNotExist` exception.
  - **Subqueries**: Supported parsing nested `QuerySet` filter objects into `<table_name>(SELECT id FROM ...)` syntax for complex joins.
- **Built-In Mixins**: Introduced `TimestampMixin` (`created_at`/`updated_at`) and `SoftDeleteMixin` (`deleted_at` markers replacing real deletes) in `surrealengine/mixins.py`.
- **Document Level Hooks**: Added a `.clean()` hook to `Document` executed prior to `.save()` and `.save_sync()` to power explicit custom validation.


## [0.9.5] - 2026-02-20

### Added
- **SurrealDB 3.0.0 Compatibility**: Upgraded schema generation, query functionality, and FTS syntax to seamlessly support SurrealDB 3.0.0.
- **Reference Fields**: Added `reference=True` support to `ReferenceField`.
- **Bidirectional Graph Relations**: Implemented `IncomingReferenceField` (translates to `COMPUTED <~model`) for powerful 3.0.0 graph relationships.
- **Computed Fields**: Implemented `ComputedField` (translates to `COMPUTED { expr }`) mapping.
- **Asynchronous Events**: Added `async_run=True` to `Event` class for asynchronous hooks.
- **Advanced Set Handling**: Updated `SetField` schema generation to use `VALUE $value.distinct()`.
- **New Transaction API**: Implemented a query-buffering Write-Behind Proxy for transactions via context managers (`async with transaction()`) and decorators (`@transactional`). Fully bypasses the state limitations in the python SDK.

### Fixed
- **Query Bug Fix**: Fixed RecordID serialization on graph node edges and relations.
- **Index Syntax**: Updated FTS index natively to `FULLTEXT ANALYZER`.
- **Function Syntax**: Updated function call syntax to match 3.0.0 requirements (e.g., `type::is_record()`).

## [0.7.0] - 2026-01-22

### Added
- **Vector Search Support**: Support for HNSW vector indexes via `Meta.indexes` (using `dimension`, `dist`, `m`, `efc`, `m0`, `lm` params).
- **Full Text Search Support**: Support for FTS with BM25 and Highlighting via `Meta.indexes` (using `bm25` and `highlights` params).
- **Events Support**: Support for `DEFINE EVENT` logic via `Meta.events` and the new `Event` class.
- **Functions Support**: Added `@surreal_func` decorator to define SurrealDB stored functions directly from Python, with automatic `DEFINE FUNCTION` statement generation via `generate_function_statements()`.  Will be adding future .call() method onto QuerySet and Document objects to call the function.
- **Top-level Exports**: `RecordIDField`, `Event`, `surreal_func`, and `SurrealFunction` are now exported from the top-level `surrealengine` package.
- **Reactive Queries**: Added `ReactiveQuerySet` and `ReactiveDocument` to support reactive queries and documents.
- **Embedded Documents**: Added `EmbeddedDocument` and `EmbeddedField` to support structured, nested objects with validation and schema generation.
  - Supports recursive nesting of `EmbeddedDocument`s.
  - Generates correct `DEFINE FIELD parent.child ...` schema statements for nested fields including `DictField` with schema.
- **Nested Change Tracking**: Implemented automatic change tracking for mutable nested objects.
  - In-place modifications to `EmbeddedDocument` fields, `ListField` (append, extend, etc.), and `DictField` are now detected and persisted automatically by `save()`.
  - Nested objects loaded from the database are automatically wrapped in tracking proxies (`TrackedList`, `TrackedDict`).
- **Polyglot API**: `Document` and `QuerySet` methods now automatically adapt to the active connection context (Sync vs Async).
  - Methods like `.save()`, `.delete()`, `.get()`, `.all()`, etc., can now be called synchronously when using a sync connection, without needing explicit `_sync` suffixes (though `_sync` methods remain available).
- **Zero-Copy Accelerator (Rust)**: Integrated `surrealengine_accelerator`, a Rust-based extension built with PyO3/Maturin.
  - Improves deserialization performance for large result sets.
  - `RawSurrealConnection` added to leverage the accelerator for zero-copy Arrow/Polars data transfers.
- **Environment**: Added explicit `Python 3.12` support and `Rust` toolchain to `devcontainer` setup for improved development experience and performance (maturin builds).

### Fixed
- **RecordID Compatibility**: Fixed `RecordIDField.validate` to correctly access `table_name` on `RecordID` objects, resolving a compatibility issue with the latest `surrealdb` SDK.
- **Transaction Pooling**: Fixed critical bug in `SurrealEngineAsyncConnection.transaction` where `use_pool=True` caused operations to interpret `BEGIN`, queries, and `COMMIT` on different connections. Implemented connection pinning using `ContextVar` to ensure transactional integrity.
- **Aggregation/View Parsing**: Fixed `AggregationPipeline` and `MaterializedView` failing to parse complex expressions (e.g., function calls in `GROUP BY`) or string literals containing keywords. Implemented robust parser-aware field splitting.
- **Docstrings**: Synchronized docstrings in `connection.py` and `document.py` to match the current v0.5.x feature set and behavior.
- **Sync API Context**: Fixed `RuntimeError` and `AttributeError` when using `Document` methods in synchronous contexts. Connections now correctly track their context (Sync/Async).
- **Coroutine Leaks**: Fixed issue where `objects.get()`, `create_table()`, and other descriptor methods would return unawaited coroutines in synchronous mode. They now correctly execute synchronously when appropriate.
- **ID Field Access**: Fixed issue where `document.id` returned `None` after `save()` in sync mode. Root causes: (1) `to_db()` was sending `None` for optional fields to SCHEMAFULL tables causing database errors, (2) schema generation wasn't wrapping non-required fields in `option<type>`, and (3) `Document.id` field descriptor didn't have its `name` attribute set.
- **Rust Accelerator Debugging**: Improved error reporting in `surrealengine_accelerator` to provide detailed messages when CBOR parsing fails or when the database returns an error status, instead of a generic parsing error.
- **Dependencies**: Added `cbor2` and `pyarrow` to `pyproject.toml` as they are required for Zero-Copy features.
- **Devcontainer**: Fixed issues with stale code loading and volume mounting in Docker development environments.
- **QuerySet Update**: Fixed `QuerySet.update()` returning duplicate/bogus objects by correctly handling the database response structure (list of dicts vs nested list).
- **Query Filter Logic**: Fixed critical regression in `BaseQuerySet.filter` where complex queries (using `Q` objects or `QueryExpression`) were not being correctly applied to the queryset.
- **Async Awaitability**: Fixed "object is not awaitable" errors in `schemaless.py` event handlers and `ReactiveQuerySet`, ensuring consistent async behavior.
- **Connection Imports**: Fixed `ImportError` for optional dependencies (`websockets`, `cbor2`) in `raw_connection.py`, improving robustness in minimal environments.
- **Relation Updates**: Fixed `AttributeError` in `relation_update.py` when determining the active client.
- **Bulk Safe Access**: Fixed unsafe `QuerySet` instantiation in `descriptor.py` by enforcing owner existence checks.
- **Ergonomic Rel Accessor**: Fixed `RelationshipAccessor` to be callable, allowing `user.rel.follows(User)` syntax for specific target traversals.
- **Update Query Syntax**: Fixed invalid SurrealQL generation in `QuerySet.update()` by correctly reordering SET and WHERE clauses.
- **Async Connection Safety**: Fixed `asyncio.gather` crashes by prioritizing async connections when a running event loop is detected.
- **Bulk Create Performance**: Optimized `bulk_create` to use native SDK `insert` for documents without IDs, improving performance via Rust serialization.
- **Materialized Views Connection**: Fixed `RuntimeError` in `MaterializedView.create()` when using `async_mode=None` (polyglot connection resolution).
- **Aggregation Pipeline**: Fixed `AttributeError` in `MaterializedView` when using `AggregationPipeline` as input query (support `build_query()` method).
- **Document Hydration**: Fixed `KeyError`/missing fields when loading documents with dynamic fields (e.g., from views or aggregations) by relaxing strict mode validation during `from_db`.
- **Document Access**: Implemented `__getitem__` and `__setitem__` on `Document`, allowing dictionary-style access to fields (e.g., `doc['field']`), including dynamic fields not in the schema.



### Changed
- **Refactoring**: `QuerySetDescriptor` and `Document` internals refactored to support the Polyglot pattern, reducing code duplication and improving maintainability.

### Maintenance
- **Code Quality**: Applied comprehensive linting fixes across the codebase (`src/surrealengine`), including import sorting, type hint corrections (`materialized_view.py`), and removal of redundant code (`document.py`).
- **Configuration**: JSON config and benchmark scripts (`benchmark_zero_copy.py`) are now explicitly excluded from strict linting in `pyproject.toml`.

## [0.6.0] - 2025-12-30

### Added
- **Pythonic Query Expressions**: Implemented operator overloading for `Field` objects, enabling standard Python comparison operators ('>', '<', '==', '&', '|', '~') for building queries.
  - Added support for `startswith`, `endswith` operator methods on `Field` class.
- **Fluent Graph Builder**: Added `.out()`, `.in_()`, and `.both()` methods to `QuerySet` and `Document.objects` for intuitive graph traversal.
- **Magic Relation Accessors**: Added `.rel` property to `Document` for direct, fluent access to relationships starting from a document instance (e.g., `user.rel.friends`).
- **Decorator-based Signals**: Introduced `@receiver` decorator and `SignalProxy` wrappers, allowing signal handlers (like `@pre_save`) to be defined directly as methods within `Document` classes.
- **Manager API Consistency**: expanded `Document.objects` (QuerySetDescriptor) to expose all `QuerySet` methods directly, including `traverse`, `shortest_path`, `with_index`, `no_index`, `live`, `update`, `delete`, and `aggregate`. This enables consistent method chaining on the manager itself (e.g., `User.objects.traverse(...)`).

### Fixed
- **Relation Document Saving**: Fixed `RelationDocument.save()` to correctly handle manual `RecordID` casting for `in` and `out` fields, improving developer experience when creating relations manually.


## [0.5.1] - 2025-12-30

### Fixed
- **Documentation Consistency**: Unified the documentation structure to ensure consistent navigation menus across User Guide and API Reference sections.
- **API Reference Consolidation**: Cleaned up redundant auto-generated API pages and merged orphaned modules (`graph`, `schemaless`, `base_query`, `pagination`, etc.) into curated reference pages.
- **Docstring Formatting**: Corrected numerous docstring errors, fixed indentation issues, and converted Markdown-style code blocks to ReStructuredText (RST) across the core codebase (specifically in `Document` and `QuerySet` classes).
- **Core Import Fix**: Fixed a missing `ValidationError` import in `document.py` that was causing documentation build failures.
- **Field Documentation**: Fixed incorrect module paths in `api/fields.rst` ensuring all field classes are correctly documented via `autodoc`.
- **Sphinx Build Warnings**: Resolved all remaining documentation warnings, including duplicate object descriptions and title underline mismatches.

## [0.5.0] - 2025-12-30

### Added
- **QuerySet Enhancements**:
  - `omit(*fields)`: Exclude specific fields from the results.
  - `timeout(duration)`: Set a timeout for the query execution (e.g., "5s").
  - `tempfiles(value)`: Enable or disable using temporary files for large queries.
  - `with_explain(full=False)`: Builder method to explain the query execution plan. `explain()` and `explain_sync()` now also support `full=True` argument.
  - `no_index()`: Use `WITH NOINDEX` clause to bypass indexes.
  - `group_by(all=True)`: Support for `GROUP ALL` clause.
- **Advanced Filter Operators**: Added support for SurrealDB set operators including:
  - `contains_any`, `contains_all`, `contains_none`
  - `inside`, `not_inside`
  - `all_inside`, `any_inside`, `none_inside`
- **Live Query Ergonomics**:
  - `LiveEvent` class: Typed event objects yielding `action` (CREATE/UPDATE/DELETE), `data`, `ts`, and `id`.
  - `action` filtering: `QuerySet.live(action="CREATE")` or `action=["CREATE", "UPDATE"]` to filter events client-side.
- **Materialized Views**:
  - `create(overwrite=True)` / `create(if_not_exists=True)`: Support for `OVERWRITE` and `IF NOT EXISTS` clauses in `DEFINE TABLE`.
  - Improved `GROUP BY` parsing to robustly handle `QuerySet` grouping configuration.

### Changed
- **Deprecation**: `MaterializedView.refresh()` and `refresh_sync()` are now deprecated as SurrealDB views are live and do not require manual refreshing.
- **Explain Method**: `QuerySet.explain()` now supports `full=True` to retrieve the full execution plan including trace.

## [0.4.1] - 2025-12-19

### Added
- **Embedded Database Support**: Full support for connection schemes `mem://`, `surrealkv://`, and `file://` utilizing the underlying SDK's native embedded capabilities.
- **Sync API Parity**: Added `Document.update_sync()`, `Document.save_sync()`, `Document.refresh_sync()`, and `RelationDocument.update_sync()` to match async capabilities.
- **Data Type Compliance**: Core fields (`DurationField`, `RangeField`, `GeometryField`, `TableField`, `RecordIDField`) now natively support and preserve `surrealdb` SDK objects (`Duration`, `Range`, `Geometry`, `Table`, `RecordID`).

### Changed
- **Strict Return Types**: Fields like `RecordIDField` now return `surrealdb.RecordID` objects instead of strings, improving type safety.
- **Improved Serialization**: Refactored `Document.save` and `Document.update` logic to share a unified serialization creation pipeline, fixing CBOR errors with `Datetime` objects.
- **Refactoring**: Merged `document_update.py` into `document.py` for cleaner architecture.
- **BaseQuerySet**: Updated to remove legacy dependencies and improve query building robustness.

### Fixed
- **CBOR Serialization**: Fixed `ValueError: CBOR text data type must be str` when saving `datetime` objects.
- **ReferenceField Bug**: Fixed issue where `ReferenceField` was incorrectly converting `RecordID` objects to strings during serialization.
- **Geometry Validation**: Enhanced `GeometryField` to strictly validate closed linear rings for Polygons.
- **Default Values**: Fixed issue where default values were not persisted when creating documents with manually specified IDs.

### Enhanced
- **Immutable Filtering**: `BaseQuerySet.filter()` now returns a new queryset instance, preventing accidental mutation of the original queryset.
- **Advanced `Q` Object Handling**: The `filter` method now correctly handles complex, nested `Q` objects for more powerful and intuitive query construction.
- **Combined Queries**: `filter()` now supports passing both a `Q` object and keyword arguments simultaneously, allowing for more flexible query building.
- **Robust `to_where_clause`**: The `Q.to_where_clause()` method has been rewritten to correctly handle nested `Q` objects and generate valid `WHERE` clauses for complex queries.

### Fixed
- Corrected the `VALUE` keyword to `DEFAULT` in the schema generation for document fields.
- Improved the `serialize_http_safe` function to correctly handle `IsoDateTimeWrapper` objects, preventing potential issues with datetime serialization.

## [0.3.0] - 2025-09-01

### Added
- Expression and query building
  - Expr is now a single class with a working CASE builder: `Expr.case().when(...).else_(...).alias(...)`
  - `Expr.var(name)` for `$vars` and `Expr.raw(...)` for trusted fragments
  - String functions aligned with SurrealDB v2: `string::starts_with`, `string::ends_with`, `string::contains`, `string::matches`
- Escaping utilities
  - Public `escape_literal` and `escape_identifier`; builders use these consistently
- Aggregation and materialized views
  - AggregationPipeline: response normalization (returns list of row dicts), safe escaping in `match()`/`having()`, and injects `GROUP BY`/`GROUP ALL` when needed
  - Materialized functions updated for v2: replaced `array::collect` with `array::group`; hardened `Distinct`, `GroupConcat` for scalar inputs; `DistinctCountIf` now uses `array::len(array::group(IF cond THEN [field] ELSE [] END))`
- Connection and observability
  - ContextVar‑backed per‑task default connection: `set_default_connection` / `get_default_connection`
  - Connection pooling with validation, idle pruning, retries/backoff
  - OperationQueue with backpressure policies (block | drop_oldest | error) and metrics
  - Optional OpenTelemetry spans around queries/transactions (enabled if OTEL is installed)
  - Example script: `example_scripts/connection_and_observability_example.py`
- Graph and live updates
  - QuerySet.traverse(path, max_depth=None, unique=True) to project graph traversals
  - QuerySet.live(...): async generator for LIVE subscriptions (requires direct async ws connection)
    - Example script: `example_scripts/graph_and_live_example.py`
- RelationDocument helpers
  - `RelationDocument.find_by_in_documents(...)` and sync variant for batch inbound lookups
- Document/Relation updates
  - Added `update()` and `update_sync()` on Document and RelationDocument for partial updates without data loss

### Changed
- Centralized escaping in BaseQuerySet, AggregationPipeline, and Expr; removed ad‑hoc json.dumps usage for literals
- SurrealQL builder ensures `FETCH` is emitted as the last clause to avoid parse errors
- LIVE subscription path: replaced debug print statements with logger.debug to avoid leaking to stdout and to integrate with standard logging
- Docstring improvements across key APIs (e.g., QuerySet.live()) for richer IDE hints

### Fixed
- BaseQuerySet condition building now uses `escape_literal` consistently, including URL handling and arrays; preserves unquoted RecordIDs in INSIDE/NOT INSIDE arrays
- Materialized array functions migrated to v2 semantics; `DistinctCountIf` produces correct distinct counts without function argument errors
- Schema regex assertions now use `string::matches($value, pattern)` with proper literal escaping
- AggregationPipeline results are normalized (no more `'str'.get` errors in examples)
- Correct formatting for INSIDE/NOT INSIDE arrays containing RecordIDs (record ids unquoted)
- Document.save() automatically uses `update()` for RelationDocument to prevent unintended field removal
- Fixed TypeError in document update isinstance check

### Notes
- LIVE queries currently require a direct async websocket client (pooling client does not support LIVE)
- `returning=` is supported on `QuerySet.update(...)`; other mutations may follow in a future release

## [0.2.1] - 2025-07-02

### Added
- **Query Expression System**: Advanced query building with Q objects and QueryExpression
  - **Q objects** for complex boolean logic supporting AND (&), OR (|), and NOT (~) operations
  - **QueryExpression class** for comprehensive query building with FETCH, ORDER BY, GROUP BY, LIMIT, and START clauses
  - **objects(query) syntax** - Alternative to filter() allowing direct query object passing: `User.objects(Q(active=True))`
  - **filter(query) enhancement** - Now accepts Q objects and QueryExpressions in addition to kwargs
  - **Raw query support** with `Q.raw()` for custom SurrealQL WHERE clauses
  - **FETCH integration** - QueryExpression with FETCH automatically dereferences related documents
  - **Django-style operators** - Support for field__operator syntax (gt, lt, gte, lte, ne, in, contains, startswith, endswith, regex)
  - **Method chaining** - Full compatibility with existing queryset methods (limit, order_by, fetch, etc.)
  - **Synchronous support** - All query expression features work with both async and sync operations

### Fixed
- **String function compatibility** - Updated to use correct SurrealDB v2.x string function names (`string::starts_with` instead of `string::startsWith`, `string::ends_with` instead of `string::endsWith`)

### Added (Continued)
- **DataGrid API Support**: Comprehensive frontend integration for data table libraries
  - Efficient SurrealDB query optimization replacing Python-based filtering with database-native operations
  - Support for BootstrapTable.js format (maintaining backward compatibility with existing APIs)
  - DataTables.js parameter conversion and response formatting
  - Pagination, sorting, filtering, and search functionality optimized at the database level
  - `get_grid_data()` and `get_grid_data_sync()` helper functions for easy route integration
  - `DataGridQueryBuilder` class for building complex filtered queries
  - Parameter conversion utilities: `parse_datatables_params()` and `format_datatables_response()`
  - Performance benefits: Only fetch required data, leverage SurrealDB indexes, reduce memory usage
  - Drop-in replacement for existing route logic - reduces 50+ lines of filtering code to a single function call

## [0.2.0] - 2024-06-28

### Added
- Implemented advanced connection management features:
  - Connection pooling with configurable pool size, connection reuse, validation, and cleanup
  - Integration of connection pools with Document models for seamless use in async applications
  - Connection timeouts and retries with exponential backoff
  - Automatic reconnection with event-based triggers and operation queuing
  - Connection string parsing with support for connection options
- Pagination support across all query methods with `page(number, size)` method
- Made dependencies optional: signals (blinker) and jupyter (notebook) can now be installed separately
- Added `PaginationResult` class for enhanced pagination with metadata
- Added new field types: EmailField, URLField, IPAddressField, SlugField, ChoiceField
- Added proper logging system with SurrealEngineLogger class
- Added native SurrealDB type support with LiteralField and RangeField
- Enhanced SetField to ensure uniqueness during validation
- Added TimeSeriesField for time series data with metadata support
- Added materialized views support with MaterializedView class and Document.create_materialized_view method
- Enhanced materialized views with support for aggregation functions (count, mean, sum, min, max, array_collect) and custom field selection
- Added `get_raw_query()` method to BaseQuerySet to get the raw query string without executing it, allowing for manual execution or modification of queries
- Added `execute_raw_query()` and `execute_raw_query_sync()` methods to MaterializedView to execute raw queries against materialized views
- Added field-level indexing with `indexed`, `unique`, `search`, and `analyzer` parameters
- Added support for multi-field indexes with the `index_with` parameter
- Added aggregation pipelines with the `AggregationPipeline` class for complex data transformations
- Added additional aggregation functions: Median, StdDev, Variance, Percentile, Distinct, GroupConcat
- Added automatic reference resolution with `Document.get(dereference=True)` and `Document.resolve_references()` methods
- Added JOIN-like operations with `QuerySet.join()` method for efficient retrieval of referenced documents
- Enhanced RelationField with `get_related_documents()` method for bidirectional relation navigation
- **PERFORMANCE IMPROVEMENT**: Updated all reference/dereference code to use SurrealDB's native FETCH clause instead of manual resolution:
  - `ReferenceField.from_db()` now handles fetched documents automatically
  - `RelationField.from_db()` now handles fetched relations automatically  
  - `Document.resolve_references()` uses FETCH queries for efficient bulk resolution
  - `Document.get()` with `dereference=True` uses FETCH for single-query reference resolution
  - `QuerySet.join()` methods use FETCH clauses internally for better performance
  - Maintains full backward compatibility with fallback to manual resolution if FETCH fails
- **MAJOR PERFORMANCE ENHANCEMENT**: Implemented comprehensive query performance optimizations:
  - **Auto-optimization for `id__in` filters**: Automatically converts `filter(id__in=[...])` to direct record access syntax `SELECT * FROM user:id1, user:id2, user:id3` for up to 3.4x faster queries
  - **New convenience methods**: Added `get_many(ids)` and `get_range(start_id, end_id)` for optimized bulk record retrieval using direct record access and range syntax
  - **Smart filter optimization**: Automatic detection of ID range patterns (`id__gte` + `id__lte`) and conversion to optimized range queries `SELECT * FROM table:start..=end`
  - **Developer experience tools**: 
    - `explain()` and `explain_sync()` methods for query execution plan analysis
    - `suggest_indexes()` method for intelligent index recommendations based on query patterns
  - **Optimized bulk operations**: Enhanced `update()` and `delete()` methods with direct record access for bulk ID operations, improving performance for large datasets
  - **Universal ID support**: All optimizations work seamlessly with both auto-generated IDs and custom IDs, maintaining backward compatibility

### Changed
- Updated README.md with instructions for installing optional dependencies
- Improved pagination ergonomics with the `page(number, size)` method
- Marked "Implement schema registration with SurrealDB" as completed in tasks.md
- Removed JSONField and replaced it with DictField for better functionality and consistency
- Refactored fields.py into a directory structure with separate modules for better organization and maintainability

### Fixed
- Fixed pagination support to work with all query methods, not just filter()
- Enhanced ReferenceField to properly handle RecordID objects
- Fixed DictField nested field access in queries using double underscore syntax (e.g., `settings__theme="dark"`)
- Added support for nested fields in DictFields when using schemafull tables
- Fixed IPAddressField to properly handle the 'version' parameter for backward compatibility
- Fixed issue with docstring comments in create_table method causing parsing errors
- Removed debug print statements and commented-out code for cleaner codebase
- **CRITICAL FIX**: Fixed ID formatting issue in upsert operations where numeric string IDs like "testdoc:123" were being stored incorrectly, causing retrieval failures

## [0.1.0] - 2023-05-12

### Added
- Initial release of SurrealEngine
- Basic document model with field validation
- Query functionality with filtering and pagination
- Schemaless API for flexible database access
- Support for both synchronous and asynchronous operations
- Connection management with connection registry
- Transaction support
- Relation management with graph traversal
