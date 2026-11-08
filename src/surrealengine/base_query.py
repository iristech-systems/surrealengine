import datetime
from typing import Any, Dict, List, Optional, Tuple, Union, TypeVar
from .exceptions import MultipleObjectsReturned, DoesNotExist
from surrealdb import RecordID
from .pagination import PaginationResult
from .record_id_utils import RecordIdUtils
from .surrealql import (
    escape_identifier,
    escape_literal,
    escape_record_id_part,
    escape_record_id_str,
    format_traversal_path,
)

T = TypeVar("T", bound="BaseQuerySet")

_ALLOWED_VECTOR_METRICS = {
    "COSINE",
    "EUCLIDEAN",
    "MANHATTAN",
    "MINKOWSKI",
    "HAMMING",
    "CHEBYSHEV",
}

_ALLOWED_VECTOR_SIMILARITY_METRICS = {
    "COSINE",
    "JACCARD",
    "PEARSON",
}


# Import these at runtime to avoid circular imports
def _get_connection_classes():
    from .connection import SurrealEngineAsyncConnection, SurrealEngineSyncConnection

    return SurrealEngineAsyncConnection, SurrealEngineSyncConnection


class BaseQuerySet:
    """Base query builder for SurrealDB.

    This class provides the foundation for building queries in SurrealDB.
    It includes methods for filtering, limiting, ordering, and retrieving results.
    Subclasses must implement specific methods like _build_query, all, and count.

    Attributes:
        connection: The database connection to use for queries
        query_parts: List of query conditions (field, operator, value)
        limit_value: Maximum number of results to return
        start_value: Number of results to skip (for pagination)
        order_by_value: Field and direction to order results by
        group_by_fields: Fields to group results by
        split_fields: Fields to split results by
        fetch_fields: Fields to fetch related records for
        with_index: Index to use for the query
    """

    def __init__(self, connection: Any) -> None:
        """Initialize a new BaseQuerySet.

        Args:
            connection: The database connection to use for queries
        """
        self.connection = connection
        self.query_parts: List[Tuple[str, str, Any]] = []
        self.limit_value: Optional[int] = None
        self.start_value: Optional[int] = None
        self.order_by_value: Optional[Tuple[str, str]] = None
        self.order_by_fields: List[Tuple[str, str]] = []
        self.order_by_raw_value: Optional[str] = None
        self.group_by_fields: List[str] = []
        self.split_fields: List[str] = []
        self.fetch_fields: List[str] = []
        self._with_index: Optional[str] = None
        self.select_fields: Optional[List[str]] = None
        self.omit_fields: List[str] = []
        self.timeout_value: Optional[str] = None
        self.tempfiles_value: bool = False
        self.explain_value: bool = False
        self.explain_full_value: bool = False
        self.version_value: Optional[Any] = None
        self.version_is_raw: bool = False
        self.freshness_mode: Optional[str] = None
        self.sync_manager: Optional[Any] = None
        self.group_by_all: bool = False
        self.distinct_value: Optional[str] = None
        self._query_params: Dict[str, Any] = {}
        # Graph traversal state
        self._traversal_path: Optional[str] = None
        self._traversal_unique: bool = True
        self._traversal_max_depth: Optional[int] = None
        self._from_traversal_target: Optional[str] = None
        # Performance optimization attributes
        self._bulk_id_selection: Optional[List[Any]] = None
        self._id_range_selection: Optional[Tuple[Any, Any, bool]] = None
        self._prefer_direct_access: bool = False
        self._select_value_field: Optional[str] = None
        self._from_only: bool = False

    def is_async_connection(self) -> bool:
        """Check if the connection is asynchronous.

        Returns:
            True if the connection is asynchronous, False otherwise
        """
        SurrealEngineAsyncConnection, SurrealEngineSyncConnection = (
            _get_connection_classes()
        )
        return isinstance(self.connection, SurrealEngineAsyncConnection)

    def _resolve_sync_manager(self) -> Optional[Any]:
        if self.sync_manager is not None:
            return self.sync_manager
        try:
            from .context import get_active_sync_manager

            return get_active_sync_manager()
        except Exception:
            return None

    def _get_execution_connection(self, model_cls: Optional[Any] = None) -> Any:
        """Pick remote/local connection based on freshness policy."""
        if not self.freshness_mode:
            return self.connection

        manager = self._resolve_sync_manager()
        if manager is None:
            return self.connection

        try:
            route = manager.choose_route(model_cls, self.freshness_mode)
            exec_connection = manager.get_connection(route)
            manager.record_route(route)
            return exec_connection or self.connection
        except Exception:
            return self.connection

    def filter(self: T, query=None, **kwargs) -> T:
        """Add filter conditions to the query with automatic ID optimization.

        # ... (implementation same)
        """
        # Clone first to avoid mutating the original queryset
        result = self if (query is None and not kwargs) else self._clone()
        if query:
            # Handle QueryExpression
            if hasattr(query, "apply_to_queryset"):
                result = query.apply_to_queryset(result)
            # Handle Q object
            elif hasattr(query, "to_conditions"):
                if getattr(query, "params", None):
                    result._query_params.update(query.params)
                conditions = query.to_conditions()
                if conditions:
                    result.query_parts.extend(conditions)
                else:
                    # Fallback to raw WHERE clause for complex queries
                    try:
                        where_clause = query.to_where_clause(queryset=result)
                    except TypeError:
                        where_clause = query.to_where_clause()
                    if where_clause:
                        result.query_parts.append(("__raw__", "=", where_clause))

        # Handle kwargs
        for key, value in kwargs.items():
            # Check for subqueries (if value is a QuerySet)
            if hasattr(value, "_build_query"):
                # Compile the QuerySet into a subquery string
                compiled_subquery = value._build_query()
                # Wrap the subquery in parentheses for SurrealQL
                subquery_str = f"({compiled_subquery})"

                if "__" in key:
                    parts = key.split("__")
                    field_name = parts[0]
                    operator = parts[1]

                    op_map = {
                        "in": "IN",
                        "nin": "NOT IN",
                        "eq": "=",
                        "ne": "!=",
                    }
                    op = op_map.get(operator, "=")

                    # Store as a raw condition to avoid parameterization on the subquery itself
                    result.query_parts.append(
                        ("__raw__", "=", f"{field_name} {op} {subquery_str}")
                    )
                else:
                    # Default to exactly equal to the subquery result
                    result.query_parts.append(
                        ("__raw__", "=", f"{key} = {subquery_str}")
                    )
            else:
                if "__" in key:
                    parts = key.split("__")
                    field_name = parts[0]
                    operator = parts[1]

                    # Map operators
                    op_map = {
                        "gt": ">",
                        "lt": "<",
                        "gte": ">=",
                        "lte": "<=",
                        "ne": "!=",
                        "in": "IN",
                        "nin": "NOT IN",
                        "contains": "CONTAINS",
                        "startswith": "STARTSWITH",
                        "endswith": "ENDSWITH",
                        "regex": "REGEX",
                        "search": "SEARCH",
                        "match": "SEARCH",
                        "knn": "KNN",
                    }
                    op = op_map.get(operator, "=")
                    result.query_parts.append((field_name, op, value))
                else:
                    result.query_parts.append((key, "=", value))

        return result

    @staticmethod
    def _extract_endpoint_id(endpoint: Any) -> Any:
        """Extract a record ID from a Document instance, RecordID, dict, or string."""
        if isinstance(endpoint, RecordID):
            return endpoint
        if isinstance(endpoint, dict) and "id" in endpoint:
            return endpoint["id"]
        if hasattr(endpoint, "id") and not isinstance(endpoint, (str, bytes)):
            rid = getattr(endpoint, "id")
            if not rid:
                raise ValueError(
                    f"Cannot filter by unsaved {endpoint.__class__.__name__} instance (id is None)"
                )
            return rid
        return endpoint

    def where_in(self: T, source: Any, *more_sources: Any) -> T:
        """Filter relation/edge records by their incoming (``in``) endpoint.

        Accepts a single Document/RecordID/'table:id' string, multiple positional
        endpoints, or an iterable of endpoints (emitting ``in IN [...]``).
        """
        clone = self._clone()
        if more_sources:
            items = [self._extract_endpoint_id(s) for s in (source, *more_sources)]
            clone.query_parts.append(("in", "IN", items))
        elif isinstance(source, (list, tuple, set)):
            items = [self._extract_endpoint_id(s) for s in source]
            clone.query_parts.append(("in", "IN", items))
        else:
            clone.query_parts.append(("in", "=", self._extract_endpoint_id(source)))
        return clone

    def where_out(self: T, target: Any, *more_targets: Any) -> T:
        """Filter relation/edge records by their outgoing (``out``) endpoint.

        Accepts a single Document/RecordID/'table:id' string, multiple positional
        endpoints, or an iterable of endpoints (emitting ``out IN [...]``).
        """
        clone = self._clone()
        if more_targets:
            items = [self._extract_endpoint_id(t) for t in (target, *more_targets)]
            clone.query_parts.append(("out", "IN", items))
        elif isinstance(target, (list, tuple, set)):
            items = [self._extract_endpoint_id(t) for t in target]
            clone.query_parts.append(("out", "IN", items))
        else:
            clone.query_parts.append(("out", "=", self._extract_endpoint_id(target)))
        return clone

    def where_edge(
        self: T,
        source: Any = None,
        target: Any = None,
        **attrs: Any,
    ) -> T:
        """Filter relation/edge records by ``in`` (source), ``out`` (target), and edge attributes."""
        result = self._clone()
        if source is not None:
            result = result.where_in(source)
        if target is not None:
            result = result.where_out(target)
        if attrs:
            result = result.filter(**attrs)
        return result

    def between(
        self: T,
        source: Any = None,
        target: Any = None,
        **attrs: Any,
    ) -> T:
        """Alias for :meth:`where_edge` filtering an edge between *source* (``in``) and *target* (``out``)."""
        return self.where_edge(source=source, target=target, **attrs)

    def bind(
        self: T,
        params: Optional[Dict[str, Any]] = None,
        **kw_params: Any,
    ) -> T:
        """Bind query parameters (``$param``) for execution with this QuerySet."""
        clone = self._clone()
        if params:
            clone._query_params.update(params)
        if kw_params:
            clone._query_params.update(kw_params)
        return clone

    def where_raw(
        self: T,
        clause: str,
        params: Optional[Dict[str, Any]] = None,
        **kw_params: Any,
    ) -> T:
        """Append a raw SurrealQL ``WHERE`` predicate with optional bound parameters."""
        clone = self._clone()
        cleaned = (clause or "").strip()
        if cleaned:
            if " OR " in cleaned.upper() and not (
                cleaned.startswith("(") and cleaned.endswith(")")
            ):
                cleaned = f"({cleaned})"
            clone.query_parts.append(("__raw__", "=", cleaned))
        if params:
            clone._query_params.update(params)
        if kw_params:
            clone._query_params.update(kw_params)
        return clone

    def with_traversal(
        self: T,
        alias: str,
        *hops: Any,
        path: Optional[str] = None,
        direction: str = "out",
        target: Any = None,
        wildcard_fields: bool = True,
    ) -> T:
        """Project a single- or multi-hop graph traversal into the ``SELECT`` list as ``alias``.

        Examples:
            >>> qs.with_traversal("friends", "->knows->users")
            >>> qs.with_traversal("authored_articles", ("out", "authored", "articles"), wildcard_fields=True)
            >>> qs.with_traversal("inbound_refs", "referenced_by", direction="in")
        """
        clone = self._clone()
        hop_args = (path,) if path is not None and not hops else hops
        formatted = format_traversal_path(*hop_args, direction=direction, target=target)
        if wildcard_fields and formatted and not formatted.endswith(".*"):
            formatted = f"{formatted}.*"
        safe_alias = escape_identifier(str(alias))
        clone._append_select_expression(f"{formatted} AS {safe_alias}")
        return clone

    def project_traversal(
        self: T,
        alias: str,
        *hops: Any,
        path: Optional[str] = None,
        direction: str = "out",
        target: Any = None,
        wildcard_fields: bool = True,
    ) -> T:
        """Alias for :meth:`with_traversal`."""
        return self.with_traversal(
            alias,
            *hops,
            path=path,
            direction=direction,
            target=target,
            wildcard_fields=wildcard_fields,
        )

    def project_edge(
        self: T,
        alias: str,
        edge: Any,
        direction: str = "out",
        *,
        wildcard_fields: bool = True,
    ) -> T:
        """Project relation edge records (``->edge.* AS alias`` or ``<-edge.* AS alias``) into ``SELECT``."""
        clone = self._clone()
        edge_name = (
            edge._get_collection_name()
            if hasattr(edge, "_get_collection_name")
            else str(edge)
        )
        d = str(direction or "out").strip().lower()
        arrow = "<-" if d in ("<-", "in", "inbound") else ("<->" if d in ("<->", "both") else "->")
        safe_edge = escape_identifier(edge_name)
        suffix = ".*" if wildcard_fields else ""
        safe_alias = escape_identifier(str(alias))
        clone._append_select_expression(f"{arrow}{safe_edge}{suffix} AS {safe_alias}")
        return clone

    def search(self: T, text: str, *fields: Union[str, Any]) -> T:
        """Perform a full-text search using the @@ operator.

        Args:
            text: The text to search for
            *fields: Optional. Specific fields to search in. Can be field names or Field instances.
        Returns:
            A cloned QuerySet with the search condition
        """
        clone = self._clone()

        if fields:
            # Extract names if they are Field instances
            field_names = [f.name if hasattr(f, "name") else str(f) for f in fields]

            # If multiple fields, we use an OR group, typically mapping to index fields
            if len(field_names) == 1:
                clone.query_parts.append(
                    ("__raw__", "=", f"{field_names[0]} @@ {escape_literal(text)}")
                )
            else:
                parts = [f"{f} @@ {escape_literal(text)}" for f in field_names]
                group = " OR ".join(parts)
                clone.query_parts.append(("__raw__", "=", f"({group})"))
        else:
            # Basic fallback to search against a generic text field or similar
            # Often useful when `with_index` is used
            clone.query_parts.append(
                ("__raw__", "=", f"text @@ {escape_literal(text)}")
            )

        return clone

    def semantic_search(
        self: T,
        field: Union[str, Any],
        vector: Any,
        k: int = 10,
        metric: Optional[Union[str, int]] = None,
        *,
        ef: Optional[int] = None,
        bind_param: Optional[str] = None,
        distance_alias: Optional[str] = None,
        order_by_distance: bool = False,
    ) -> T:
        """Perform semantic vector search using SurrealQL KNN / HNSW syntax.

        Supports both brute-force metric KNN (``field <|K,METRIC|> $qv``) and
        HNSW index search with expansion factor ``ef`` (``field <|K,EF|> $qv``).

        Args:
            field: Vector field name (or Field instance)
            vector: Query embedding/vector (or bound parameter name like ``"$qv"`` / ``Expr.var("qv")``)
            k: Number of nearest neighbors to retrieve
            metric: Optional distance metric (or integer HNSW ``ef``). If omitted, inferred from Meta.indexes.
            ef: Optional HNSW search expansion factor (emits ``<|K,EF|>``).
            bind_param: Optional parameter name (e.g. ``"qv"``) to bind ``vector`` into query params
                instead of inlining the vector literal.
            distance_alias: Optional alias to project ``vector::distance::knn() AS <alias>``.
            order_by_distance: When True (and ``distance_alias`` is set), orders by the distance alias ASC.

        Returns:
            A cloned QuerySet with a vector KNN condition.
        """
        clone = self._clone()
        field_name = field.name if hasattr(field, "name") else str(field)
        payload = {
            "vector": vector,
            "k": k,
            "metric": metric,
            "ef": ef,
            "bind_param": bind_param,
        }
        clone.query_parts.append((field_name, "KNN", payload))
        if distance_alias:
            safe_alias = escape_identifier(str(distance_alias))
            clone._append_select_expression(f"vector::distance::knn() AS {safe_alias}")
            if order_by_distance:
                clone.order_by(str(distance_alias), "ASC")
        elif order_by_distance:
            clone._append_select_expression("vector::distance::knn() AS _knn_distance")
            clone.order_by("_knn_distance", "ASC")
        return clone

    def _normalize_vector_metric(self, metric: Union[str, int]) -> str:
        """Normalize and validate vector distance metric names or integer HNSW ef."""
        if isinstance(metric, int) and not isinstance(metric, bool):
            if metric <= 0:
                raise ValueError(f"HNSW 'ef' must be a positive integer, got {metric}.")
            return str(metric)
        normalized = str(metric).strip().upper()
        if normalized.isdigit():
            val = int(normalized)
            if val <= 0:
                raise ValueError(f"HNSW 'ef' must be a positive integer, got {metric}.")
            return str(val)
        if normalized not in _ALLOWED_VECTOR_METRICS:
            allowed = ", ".join(sorted(_ALLOWED_VECTOR_METRICS))
            raise ValueError(
                f"Unsupported vector distance metric '{metric}'. "
                f"Allowed values: {allowed}."
            )
        return normalized

    def _normalize_vector_projection_metric(self, metric: str) -> str:
        """Normalize metrics valid for `with_vector_similarity` projections.

        Supports both similarity and distance metrics.
        """
        normalized = str(metric).strip().upper()
        if normalized in _ALLOWED_VECTOR_SIMILARITY_METRICS:
            return normalized
        return self._normalize_vector_metric(normalized)

    def _validate_vector_dimension(self, field_name: str, vector_value: Any) -> None:
        """Validate query vector length against VectorField dimension when available."""
        document_class = getattr(self, "document_class", None)
        if not document_class or not hasattr(document_class, "_fields"):
            return

        field_obj = document_class._fields.get(field_name)
        expected_dim = getattr(field_obj, "dimension", None)
        if expected_dim is None:
            return

        if not isinstance(vector_value, (list, tuple)):
            raise ValueError(
                f"Vector value for field '{field_name}' must be a list/tuple, "
                f"got {type(vector_value).__name__}."
            )

        if len(vector_value) != expected_dim:
            raise ValueError(
                f"Vector dimension mismatch for field '{field_name}'. "
                f"Expected {expected_dim}, got {len(vector_value)}."
            )

    def _infer_vector_metric(
        self,
        field_name: str,
        explicit_metric: Optional[Union[str, int]],
        explicit_ef: Optional[int] = None,
    ) -> str:
        """Infer metric or HNSW ef from arguments or Meta.indexes.

        Precedence:
        1) explicit ef argument (emits integer ef for HNSW `<|K,EF|>`)
        2) explicit metric argument (metric name or integer ef)
        3) single unique ef or dist from vector index metadata for the field
        4) raise clear validation error
        """
        if explicit_ef is not None:
            if not isinstance(explicit_ef, int) or isinstance(explicit_ef, bool) or explicit_ef <= 0:
                raise ValueError(
                    f"KNN 'ef' for field '{field_name}' must be a positive integer."
                )
            return str(explicit_ef)

        if explicit_metric is not None:
            return self._normalize_vector_metric(explicit_metric)

        document_class = getattr(self, "document_class", None)
        if not document_class or not hasattr(document_class, "_meta"):
            raise ValueError(
                f"Unable to infer vector metric for field '{field_name}'; "
                "provide metric or ef explicitly."
            )

        indexes = (document_class._meta or {}).get("indexes", []) or []
        inferred_metrics: List[str] = []
        for index in indexes:
            if not isinstance(index, dict):
                continue
            if not index.get("dimension"):
                continue
            fields = index.get("fields", []) or []
            if field_name not in fields:
                continue
            if index.get("ef") is not None and not index.get("dist"):
                inferred_metrics.append(str(int(index["ef"])))
                continue
            dist = index.get("dist")
            if dist:
                inferred_metrics.append(self._normalize_vector_metric(dist))

        unique_metrics = sorted(set(inferred_metrics))
        if len(unique_metrics) == 1:
            return unique_metrics[0]

        if len(unique_metrics) > 1:
            raise ValueError(
                f"Ambiguous vector metric for field '{field_name}'. "
                f"Found multiple metrics in index metadata: {', '.join(unique_metrics)}. "
                "Provide metric explicitly."
            )

        raise ValueError(
            f"Unable to infer vector metric for field '{field_name}' from index metadata; "
            "provide metric or ef explicitly."
        )

    def _normalize_knn_payload(
        self, field_name: str, value: Any
    ) -> Tuple[Any, int, str]:
        """Normalize KNN payload into (vector_or_expr, k, metric_or_ef)."""
        vector_value: Any
        k_value: Any
        metric_value: Optional[Union[str, int]] = None
        ef_value: Optional[int] = None
        bind_param: Optional[str] = None

        if isinstance(value, dict):
            if "vector" not in value or "k" not in value:
                raise ValueError(
                    f"KNN value for field '{field_name}' must include 'vector' and 'k'."
                )
            vector_value = value.get("vector")
            k_value = value.get("k")
            metric_value = value.get("metric")
            ef_value = value.get("ef")
            bind_param = value.get("bind_param")
        elif isinstance(value, (tuple, list)):
            if len(value) == 2:
                vector_value, k_value = value
            elif len(value) == 3:
                vector_value, k_value, third = value
                if isinstance(third, int) and not isinstance(third, bool):
                    ef_value = third
                else:
                    metric_value = third
            else:
                raise ValueError(
                    f"KNN tuple/list for field '{field_name}' must be (vector, k) "
                    "or (vector, k, metric_or_ef)."
                )
        else:
            raise ValueError(
                f"KNN value for field '{field_name}' must be dict, tuple, or list."
            )

        if not isinstance(k_value, int) or isinstance(k_value, bool) or k_value <= 0:
            raise ValueError(
                f"KNN 'k' for field '{field_name}' must be a positive integer."
            )

        metric_or_ef = self._infer_vector_metric(field_name, metric_value, ef_value)

        # Allow Expr.var("qv") or "$qv" string reference to a bound parameter
        try:
            from .expr import Expr  # type: ignore
        except Exception:
            Expr = None  # type: ignore

        if Expr is not None and isinstance(vector_value, Expr):
            return vector_value, k_value, metric_or_ef
        if isinstance(vector_value, str) and vector_value.strip().startswith("$"):
            param_key = vector_value.strip()[1:]
            if param_key in self._query_params:
                bound_vec = self._query_params[param_key]
                if isinstance(bound_vec, (list, tuple)):
                    self._validate_vector_dimension(field_name, [float(v) for v in bound_vec])
            return Expr.raw(vector_value.strip()) if Expr is not None else vector_value.strip(), k_value, metric_or_ef

        if hasattr(vector_value, "tolist"):
            vector_value = vector_value.tolist()

        converted_vector = self._convert_value_for_query(field_name, vector_value)
        if hasattr(converted_vector, "tolist"):
            converted_vector = converted_vector.tolist()

        if not isinstance(converted_vector, (list, tuple)):
            raise ValueError(
                f"KNN vector for field '{field_name}' must be list/tuple-like."
            )

        vector_list = [float(v) for v in converted_vector]
        self._validate_vector_dimension(field_name, vector_list)
        if bind_param:
            clean_param = str(bind_param).lstrip("$")
            self._query_params[clean_param] = vector_list
            if Expr is not None:
                return Expr.var(clean_param), k_value, metric_or_ef
        return vector_list, k_value, metric_or_ef

    def only(self: T, *fields: str) -> T:
        """Select only the specified fields.
        # ...
        """
        clone = self._clone()
        select_fields = list(fields)
        if "id" not in select_fields:
            select_fields.append("id")
        clone.select_fields = select_fields
        return clone

    def select_value(self: T, field: Union[str, Any]) -> T:
        """Select a single field using SurrealQL ``SELECT VALUE <field>``.

        SurrealDB 3.0 ``SELECT VALUE`` returns a flat list of scalar values
        directly rather than a list of ``{field: value}`` objects.
        """
        clone = self._clone()
        field_name = field.name if hasattr(field, "name") else str(field).strip()
        if not field_name:
            raise ValueError("select_value() requires a non-empty field name")
        clone._select_value_field = field_name
        return clone

    def from_only(self: T, value: bool = True) -> T:
        """Emit ``FROM ONLY <target>`` in the generated ``SELECT`` statement."""
        clone = self._clone()
        clone._from_only = bool(value)
        return clone

    def omit(self: T, *fields: str) -> T:
        """Exclude specific fields from the results.
        # ...
        """
        clone = self._clone()
        clone.omit_fields.extend(fields)
        return clone

    def limit(self: T, value: int) -> T:
        """Set the maximum number of results to return.
        # ...
        """
        self.limit_value = value
        return self

    def start(self: T, value: int) -> T:
        """Set the number of results to skip (for pagination).
        # ...
        """
        self.start_value = value
        return self

    @staticmethod
    def _parse_order_by_spec(
        spec: Any, default_direction: str = "ASC"
    ) -> Tuple[str, str]:
        if isinstance(spec, (tuple, list)) and len(spec) == 2:
            raw_field, raw_dir = spec
            direction = str(raw_dir or "ASC").strip().upper()
        else:
            raw_field = spec
            direction = str(default_direction or "ASC").strip().upper()

        field_str = (
            raw_field.name if hasattr(raw_field, "name") else str(raw_field).strip()
        )
        if field_str.startswith("-"):
            field_str = field_str[1:].strip()
            direction = "DESC"
        elif field_str.startswith("+"):
            field_str = field_str[1:].strip()
            direction = "ASC"
        elif " " in field_str:
            parts = field_str.rsplit(None, 1)
            if len(parts) == 2 and parts[1].upper() in ("ASC", "DESC"):
                field_str = parts[0].strip()
                direction = parts[1].upper()

        if direction not in ("ASC", "DESC"):
            direction = "ASC"
        return field_str, direction

    def order_by(self: T, field: Any, *more: Any, direction: str = "ASC") -> T:
        """Set one or more fields and directions to order results by.

        Supports:
        - ``qs.order_by("age", "DESC")``
        - ``qs.order_by("-priority", "created_at")``
        - ``qs.order_by(("priority", "DESC"), ("created_at", "ASC"))``
        - Chained ``qs.order_by("priority", "DESC").order_by("created_at", "ASC")``
        """
        specs: List[Tuple[str, str]] = []
        if (
            len(more) == 1
            and isinstance(more[0], str)
            and more[0].strip().upper() in ("ASC", "DESC")
            and not isinstance(field, (tuple, list))
        ):
            specs.append(self._parse_order_by_spec(field, more[0].strip().upper()))
        else:
            raw_items: List[Any] = []
            for item in (field, *more):
                if isinstance(item, list):
                    raw_items.extend(item)
                else:
                    raw_items.append(item)
            for item in raw_items:
                specs.append(self._parse_order_by_spec(item, direction))

        for f_name, f_dir in specs:
            replaced = False
            for idx, (existing_f, _) in enumerate(self.order_by_fields):
                if existing_f == f_name:
                    self.order_by_fields[idx] = (f_name, f_dir)
                    replaced = True
                    break
            if not replaced:
                self.order_by_fields.append((f_name, f_dir))

        if self.order_by_fields:
            self.order_by_value = self.order_by_fields[0]
        self.order_by_raw_value = None
        return self

    def order_by_raw(self: T, expression: str) -> T:
        """Set a raw ORDER BY expression.

        Example:
            qs.order_by_raw("embedding <|10,COSINE|> $vec")
        """
        self.order_by_raw_value = expression.strip()
        self.order_by_value = None
        self.order_by_fields = []
        return self

    def order_by_knn(
        self: T,
        field: Union[str, Any],
        vector: Any,
        k: int = 10,
        metric: Optional[str] = None,
    ) -> T:
        """Order by vector KNN distance.

        Rewritten for SurrealDB 3.x compatibility: projects the similarity
        score into the SELECT list, orders by it, and limits to k results.

        Effectively equivalent to:
            .with_vector_similarity(field, vector, alias="_knn_sim", metric=m)
             .order_by("_knn_sim").limit(k)
        """
        clone = self._clone()
        field_name = field.name if hasattr(field, "name") else str(field)
        converted_vector = clone._convert_value_for_query(field_name, vector)
        if hasattr(converted_vector, "tolist"):
            converted_vector = converted_vector.tolist()
        if not isinstance(converted_vector, (list, tuple)):
            raise ValueError(
                f"Vector value for field '{field_name}' must be list/tuple-like."
            )
        vector_list = [float(v) for v in converted_vector]
        clone._validate_vector_dimension(field_name, vector_list)
        alias = "_knn_sim"
        resolved_metric = (metric or "COSINE").upper()
        normalized_metric = clone._normalize_vector_projection_metric(resolved_metric).lower()
        if normalized_metric in {"cosine", "jaccard", "pearson"}:
            expr = (
                f"vector::similarity::{normalized_metric}({field_name}, {escape_literal(vector_list)}) "
                f"AS {alias}"
            )
        else:
            expr = (
                f"vector::distance::{normalized_metric}({field_name}, {escape_literal(vector_list)}) "
                f"AS {alias}"
            )
        clone._append_select_expression(expr)
        order_dir = "DESC" if normalized_metric in {"cosine", "jaccard", "pearson"} else "ASC"
        clone.order_by_value = (alias, order_dir)
        clone.order_by_fields = [(alias, order_dir)]
        clone.order_by_raw_value = None
        clone.limit_value = k
        return clone

    def with_vector_similarity(
        self: T,
        field: Union[str, Any],
        vector: Any,
        alias: str = "similarity",
        metric: str = "COSINE",
    ) -> T:
        """Project vector similarity score into SELECT list.

        Example:
            qs.with_vector_similarity("embedding", vec, alias="sim")
        """
        clone = self._clone()
        field_name = field.name if hasattr(field, "name") else str(field)
        converted_vector = clone._convert_value_for_query(field_name, vector)
        if hasattr(converted_vector, "tolist"):
            converted_vector = converted_vector.tolist()
        if not isinstance(converted_vector, (list, tuple)):
            raise ValueError(
                f"Vector value for field '{field_name}' must be list/tuple-like."
            )
        vector_list = [float(v) for v in converted_vector]
        clone._validate_vector_dimension(field_name, vector_list)
        normalized_metric = clone._normalize_vector_projection_metric(metric).lower()
        if normalized_metric in {"cosine", "jaccard", "pearson"}:
            expr = (
                f"vector::similarity::{normalized_metric}({field_name}, {escape_literal(vector_list)}) "
                f"AS {alias}"
            )
        else:
            expr = (
                f"vector::distance::{normalized_metric}({field_name}, {escape_literal(vector_list)}) "
                f"AS {alias}"
            )
        clone._append_select_expression(expr)
        return clone

    def group_by(self: T, *fields: str, all: bool = False) -> T:
        """Group the results by the specified fields or group all.
        # ...
        """
        self.group_by_fields.extend(fields)
        self.group_by_all = all
        return self

    def split(self: T, *fields: str) -> T:
        """Split the results by the specified fields.
        # ...
        """
        self.split_fields.extend(fields)
        return self

    def fetch(self: T, *fields: str) -> T:
        """Fetch related records for the specified fields.
        # ...
        """
        self.fetch_fields.extend(fields)
        return self

    def get_many(self: T, ids: List[Union[str, Any]]) -> T:
        """Get multiple records by IDs using optimized direct record access.
        # ...
        """
        clone = self._clone()
        clone._bulk_id_selection = ids
        return clone

    def get_range(
        self: T,
        start_id: Union[str, Any],
        end_id: Union[str, Any],
        inclusive: bool = True,
    ) -> T:
        """Get a range of records by ID using optimized range syntax.
        # ...
        """
        clone = self._clone()
        clone._id_range_selection = (start_id, end_id, inclusive)
        return clone

    def with_index(self: T, index: str) -> T:
        """Use the specified index for the query.
        # ...
        """
        self._with_index = index
        return self

    def no_index(self: T) -> T:
        """Do not use any index for the query.
        # ...
        """
        self._with_index = "NOINDEX"
        return self

    def timeout(self: T, duration: Any) -> T:
        """Set a timeout for the query execution.
        # ...
        """
        self.timeout_value = self._normalize_timeout(duration)
        return self

    def freshness(self: T, mode: str) -> T:
        """Set freshness routing policy for query execution.

        Supported values: ``stale_ok``, ``realtime``, ``auto``.
        """
        normalized = str(mode).strip().lower()
        if normalized not in {"stale_ok", "realtime", "auto"}:
            raise ValueError("freshness mode must be one of: stale_ok, realtime, auto")
        clone = self._clone()
        clone.freshness_mode = normalized
        return clone

    def version_at(self: T, version: Any) -> T:
        """Set a VERSION clause for temporal queries."""
        clone = self._clone()
        clone.version_value = version
        clone.version_is_raw = False
        return clone

    def version_at_raw(self: T, expression: str) -> T:
        """Set a raw VERSION clause expression (e.g. ``time::now()``)."""
        clone = self._clone()
        clone.version_value = expression
        clone.version_is_raw = True
        return clone

    def search_and(self: T, text: str, *fields: Union[str, Any]) -> T:
        """Perform full-text search requiring all terms to match."""
        return self._search_with_mode("AND", text, *fields)

    def search_or(self: T, text: str, *fields: Union[str, Any]) -> T:
        """Perform full-text search where any term can match."""
        return self._search_with_mode("OR", text, *fields)

    def with_search_score(self: T, reference: int = 1, alias: str = "score") -> T:
        """Add `search::score(reference)` projection to SELECT."""
        clone = self._clone()
        expr = f"search::score({int(reference)}) AS {alias}"
        clone._append_select_expression(expr)
        return clone

    def with_search_highlight(
        self: T,
        prefix: str = "<b>",
        suffix: str = "</b>",
        reference: int = 1,
        alias: str = "highlight",
    ) -> T:
        """Add `search::highlight(prefix,suffix,reference)` projection to SELECT."""
        clone = self._clone()
        expr = (
            f"search::highlight({escape_literal(prefix)}, {escape_literal(suffix)}, "
            f"{int(reference)}) AS {alias}"
        )
        clone._append_select_expression(expr)
        return clone

    def _append_select_expression(self, expression: str) -> None:
        """Append a computed expression to SELECT projection."""
        if self.select_fields is None:
            self.select_fields = ["*", expression]
            return
        if expression not in self.select_fields:
            self.select_fields.append(expression)

    def _search_with_mode(self: T, mode: str, text: str, *fields: Union[str, Any]) -> T:
        """Build full-text search using `@@` with boolean term composition.

        We avoid SurrealQL `@AND@`/`@OR@` operators because parser support varies
        across runtimes. This keeps queries portable for SDK/embedded targets.
        """
        mode = mode.upper()
        if mode not in ("AND", "OR"):
            raise ValueError("mode must be 'AND' or 'OR'")

        clone = self._clone()
        text_value = str(text).strip()
        if not text_value:
            raise ValueError("search text cannot be empty")

        terms = [part for part in text_value.split() if part]
        joiner = " AND " if mode == "AND" else " OR "

        field_names = (
            [f.name if hasattr(f, "name") else str(f) for f in fields]
            if fields
            else ["text"]
        )

        field_conditions: List[str] = []
        for field_name in field_names:
            per_term = [f"{field_name} @@ {escape_literal(term)}" for term in terms]
            field_conditions.append(f"({joiner.join(per_term)})")

        clone.query_parts.append(("__raw__", "=", f"({' OR '.join(field_conditions)})"))
        return clone

    def _normalize_timeout(self, duration: Any) -> str:
        """Normalize timeout values to SurrealQL duration literal text."""
        if isinstance(duration, str):
            value = duration.strip()
            if not value:
                raise ValueError("timeout duration cannot be empty")
            return value

        if isinstance(duration, datetime.timedelta):
            total_us = int(duration.total_seconds() * 1_000_000)
            if total_us < 0:
                raise ValueError("timeout duration cannot be negative")
            if total_us == 0:
                return "0ns"

            days, rem_us = divmod(total_us, 86_400_000_000)
            hours, rem_us = divmod(rem_us, 3_600_000_000)
            minutes, rem_us = divmod(rem_us, 60_000_000)
            seconds, rem_us = divmod(rem_us, 1_000_000)
            millis, rem_us = divmod(rem_us, 1_000)
            micros = rem_us

            parts: List[str] = []
            if days:
                parts.append(f"{days}d")
            if hours:
                parts.append(f"{hours}h")
            if minutes:
                parts.append(f"{minutes}m")
            if seconds:
                parts.append(f"{seconds}s")
            if millis:
                parts.append(f"{millis}ms")
            if micros:
                parts.append(f"{micros}us")
            return "".join(parts) if parts else "0ns"

        try:
            from surrealdb import Duration

            if isinstance(duration, Duration):
                if hasattr(duration, "to_string"):
                    return str(duration.to_string())
                return str(duration)
        except Exception:
            pass

        raise TypeError(
            "timeout duration must be str, datetime.timedelta, or surrealdb.Duration"
        )

    def _build_version_clause(self) -> Optional[str]:
        """Build VERSION clause SQL if configured."""
        if self.version_value is None:
            return None
        if self.version_is_raw:
            return f"VERSION {self.version_value}"
        return f"VERSION {escape_literal(self.version_value)}"

    def tempfiles(self: T, value: bool = True) -> T:
        """Enable or disable using temporary files for large queries.
        # ...
        """
        self.tempfiles_value = value
        return self

    def with_explain(self: T, full: bool = False) -> T:
        """Explain the query execution plan (builder pattern).
        # ...
        """
        self.explain_value = True
        self.explain_full_value = full
        return self

    def use_direct_access(self: T) -> T:
        """Mark this queryset to prefer direct record access when possible.
        # ...
        """
        clone = self._clone()
        clone._prefer_direct_access = True
        return clone

    def _build_query(self) -> str:
        """Build the base query string.

        This method must be implemented by subclasses to generate the appropriate
        query string for the specific database operation.

        Returns:
            The query string

        Raises:
            NotImplementedError: If not implemented by a subclass
        """
        raise NotImplementedError("Subclasses must implement _build_query")

    def _build_conditions(self) -> List[str]:
        """Build query conditions from query_parts.

        This method converts the query_parts list into a list of condition strings
        that can be used in a WHERE clause.

        Returns:
            List of condition strings
        """
        conditions = []
        for field, op, value in self.query_parts:
            # Handle raw query conditions
            if field == "__raw__":
                conditions.append(value)
            # Handle special cases
            elif op == "=" and isinstance(field, str) and "::" in field:
                conditions.append(f"{field}")
            else:
                def _resolve_field_obj(field_name: str) -> Any:
                    document_class = getattr(self, "document_class", None)
                    if not document_class or not hasattr(document_class, "_fields"):
                        return None
                    field_obj = document_class._fields.get(field_name)
                    if field_obj is not None:
                        return field_obj
                    for f_obj in document_class._fields.values():
                        if getattr(f_obj, "db_field", None) == field_name:
                            return f_obj
                    return None

                def _resolve_db_field_name(field_name: str) -> str:
                    if field_name == "in_document":
                        return "in"
                    if field_name == "out_document":
                        return "out"
                    field_obj = _resolve_field_obj(field_name)
                    if field_obj is not None and getattr(field_obj, "db_field", None):
                        return str(field_obj.db_field)
                    return field_name

                # Determine if field is a RecordID / Reference / Edge endpoint field
                def _field_is_record_id(field_name: str) -> bool:
                    if field_name in ("id", "in", "out", "in_document", "out_document"):
                        return True
                    field_obj = _resolve_field_obj(field_name)
                    if field_obj is None:
                        return False
                    try:
                        from .fields.id import RecordIDField  # type: ignore
                        from .fields.reference import ReferenceField, RelationField  # type: ignore

                        return isinstance(
                            field_obj, (RecordIDField, ReferenceField, RelationField)
                        )
                    except Exception:
                        return False

                def _default_table_for_field(field_name: str) -> Optional[str]:
                    field_obj = _resolve_field_obj(field_name)
                    doc_type = getattr(field_obj, "document_type", None) or getattr(
                        field_obj, "to_document", None
                    )
                    if doc_type is not None and hasattr(doc_type, "_get_collection_name"):
                        try:
                            # Base Document has no concrete collection unless subclassed
                            if getattr(doc_type, "__name__", None) != "Document":
                                return doc_type._get_collection_name()
                        except Exception:
                            pass
                    if field_name == "id" and hasattr(self, "document_class") and self.document_class:
                        return self.document_class._get_collection_name()
                    if field_name == "id" and hasattr(self, "table_name") and self.table_name:
                        return str(self.table_name)
                    return None

                db_field = _resolve_db_field_name(field)

                # Special handling for IN and NOT IN operators
                if op in ("IN", "NOT IN"):
                    # Treat list items as record IDs if the field is an id/reference/in/out field
                    treat_items_as_ids = _field_is_record_id(field)
                    target_table = _default_table_for_field(field)

                    def _is_record_id_str(s):
                        return isinstance(s, str) and RecordIdUtils.is_valid_record_id(
                            s
                        )

                    def _format_literal(item):
                        if hasattr(item, "id") and not isinstance(
                            item, (str, bytes, dict, RecordID)
                        ):
                            item = getattr(item, "id")
                            return escape_record_id_str(item)
                        # Accept dicts with 'id'
                        if (
                            isinstance(item, dict)
                            and "id" in item
                            and _is_record_id_str(item["id"])
                            and treat_items_as_ids
                        ):
                            return escape_record_id_str(item["id"])
                        # RecordID object
                        if isinstance(item, RecordID):
                            return escape_record_id_str(item)
                        # String record id
                        if _is_record_id_str(item) and treat_items_as_ids:
                            return escape_record_id_str(item)
                        if treat_items_as_ids and target_table and isinstance(item, (str, int)):
                            normalized_item = RecordIdUtils.normalize_record_id(
                                item, target_table
                            )
                            if normalized_item and RecordIdUtils.is_valid_record_id(
                                normalized_item
                            ):
                                return escape_record_id_str(normalized_item)
                        # Fallback to escape_literal with allow_record_id_str=False on non-id fields
                        return escape_literal(
                            item, allow_record_id_str=treat_items_as_ids
                        )

                    if isinstance(value, (list, tuple, set)):
                        items = ", ".join(_format_literal(v) for v in value)
                        value_str = f"[{items}]"
                    else:
                        # Single non-iterable value - still format appropriately
                        value_str = _format_literal(value)
                    conditions.append(f"{db_field} {op} {value_str}")
                # Special handling for RecordIDs - for id, in/out, RecordIDField, ReferenceField, Document instance, or RecordID object
                elif (
                    field == "id"
                    or _field_is_record_id(field)
                    or isinstance(value, RecordID)
                    or (
                        hasattr(value, "id")
                        and hasattr(value, "_data")
                        and not isinstance(value, (str, bytes, dict))
                    )
                ):
                    raw_val = value
                    if hasattr(raw_val, "id") and not isinstance(
                        raw_val, (str, bytes, dict, RecordID)
                    ):
                        raw_val = getattr(raw_val, "id")
                    elif isinstance(raw_val, dict) and "id" in raw_val:
                        raw_val = raw_val["id"]

                    # Ensure RecordID is properly formatted and escaped
                    if isinstance(raw_val, str) and RecordIdUtils.is_valid_record_id(
                        raw_val
                    ):
                        conditions.append(
                            f"{db_field} {op} {escape_record_id_str(raw_val)}"
                        )
                    elif isinstance(raw_val, RecordID):
                        conditions.append(
                            f"{db_field} {op} {escape_record_id_str(raw_val)}"
                        )
                    else:
                        # Try to normalize the RecordID
                        table_name = _default_table_for_field(field)
                        normalized = RecordIdUtils.normalize_record_id(
                            raw_val, table_name
                        )
                        if normalized and RecordIdUtils.is_valid_record_id(normalized):
                            conditions.append(
                                f"{db_field} {op} {escape_record_id_str(normalized)}"
                            )
                        else:
                            conditions.append(
                                f"{db_field} {op} {escape_literal(raw_val, allow_record_id_str=False)}"
                            )
                elif op == "STARTSWITH":
                    conditions.append(
                        f"string::starts_with({db_field}, {escape_literal(value, allow_record_id_str=False)})"
                    )
                elif op == "ENDSWITH":
                    conditions.append(
                        f"string::ends_with({db_field}, {escape_literal(value, allow_record_id_str=False)})"
                    )
                elif op == "CONTAINS":
                    if isinstance(value, str):
                        conditions.append(
                            f"string::contains({db_field}, {escape_literal(value, allow_record_id_str=False)})"
                        )
                    else:
                        conditions.append(
                            f"{db_field} CONTAINS {escape_literal(value, allow_record_id_str=False)}"
                        )
                elif op == "REGEX":
                    conditions.append(
                        f"string::matches({db_field}, {escape_literal(value, allow_record_id_str=False)})"
                    )
                elif op in (
                    "CONTAINSANY",
                    "CONTAINSALL",
                    "CONTAINSNONE",
                    "ALLINSIDE",
                    "ANYINSIDE",
                    "NONEINSIDE",
                ):
                    # Handle new set operators
                    conditions.append(
                        f"{db_field} {op} {escape_literal(value, allow_record_id_str=False)}"
                    )
                elif op == "SEARCH":
                    conditions.append(
                        f"{db_field} @@ {escape_literal(value, allow_record_id_str=False)}"
                    )
                elif op == "KNN":
                    vector_val, k_value, metric = self._normalize_knn_payload(
                        field, value
                    )
                    conditions.append(
                        f"{db_field} <|{k_value},{metric}|> {escape_literal(vector_val)}"
                    )
                # Special handling for URL values
                elif isinstance(value, dict) and "__url_value__" in value:
                    # Extract the URL value and ensure it's properly quoted
                    url_value = value["__url_value__"]
                    conditions.append(
                        f"{db_field} {op} {escape_literal(url_value, allow_record_id_str=False)}"
                    )
                else:
                    # Convert value to database format if we have field information
                    db_value = self._convert_value_for_query(field, value)
                    # Non-record-id fields must serialize colon-containing strings as quoted JSON strings
                    conditions.append(
                        f"{db_field} {op} {escape_literal(db_value, allow_record_id_str=False)}"
                    )
        return conditions

    def _convert_value_for_query(self, field_name: str, value: Any) -> Any:
        """Convert a value to its database representation for query conditions.

        This method checks if the document class has a field definition for the given
        field name and uses its to_db() method to convert the value properly.

        Args:
            field_name: The name of the field
            value: The value to convert

        Returns:
            The converted value ready for JSON serialization
        """
        # Check if we have a document class with field definitions
        document_class = getattr(self, "document_class", None)
        if document_class and hasattr(document_class, "_fields"):
            # Get the field definition
            field_obj = document_class._fields.get(field_name)
            if field_obj and hasattr(field_obj, "to_db"):
                # Use the field's to_db method to convert the value
                try:
                    return field_obj.to_db(value)
                except Exception:
                    # If conversion fails, return the original value
                    pass

        # If no field definition or conversion failed, return original value
        return value

    def _format_record_id(self, id_value: Any) -> str:
        """Format an ID value into a proper SurrealDB record ID.

        This method handles various RecordID formats including URL-encoded versions.

        Args:
            id_value: The ID value to format

        Returns:
            Properly formatted record ID string
        """
        # Get table name if available
        table_name = None
        if hasattr(self, "document_class") and self.document_class:
            table_name = self.document_class._get_collection_name()

        # Use RecordIdUtils for comprehensive handling
        normalized = RecordIdUtils.normalize_record_id(id_value, table_name)

        # If normalization succeeded, return it
        if normalized is not None:
            return normalized

        # Fall back to original behavior if normalization fails
        if isinstance(id_value, str) and ":" in id_value:
            return id_value
        elif isinstance(id_value, RecordID):
            return str(id_value)
        elif table_name:
            return f"{table_name}:{id_value}"
        else:
            return str(id_value)

    def _format_select_value_expr(self) -> Optional[str]:
        """Format the ``SELECT VALUE <expr>`` selector if configured."""
        sv = getattr(self, "_select_value_field", None)
        if not sv:
            return None
        if any(ch in sv for ch in ("(", ")", ".", "->", "<-", " ", "[")):
            return f"SELECT VALUE {sv}"
        return f"SELECT VALUE {escape_identifier(sv)}"

    def _build_direct_record_query(self) -> Optional[str]:
        """Build optimized direct record access query if applicable.

        Returns:
            Optimized query string or None if not applicable
        """
        select_val_kw = self._format_select_value_expr()
        if select_val_kw:
            select_kw = select_val_kw
        elif self.select_fields:
            select_kw = f"SELECT {', '.join(self.select_fields)}"
        else:
            select_kw = "SELECT *"

        if self.omit_fields and not select_val_kw:
            select_kw += f" OMIT {', '.join(self.omit_fields)}"

        from_kw = "FROM ONLY" if getattr(self, "_from_only", False) else "FROM"

        # Handle bulk ID selection optimization
        if self._bulk_id_selection:
            if not self._bulk_id_selection:  # Empty list
                return None

            record_ids = [
                self._format_record_id(id_val) for id_val in self._bulk_id_selection
            ]
            target_from_kw = from_kw if len(record_ids) == 1 else "FROM"
            query = f"{select_kw} {target_from_kw} {', '.join(escape_record_id_str(str(r)) for r in record_ids)}"

            version_clause = self._build_version_clause()
            if version_clause:
                query += f" {version_clause}"

            # Add other clauses (but skip WHERE since we're using direct access)
            clauses = self._build_clauses()
            for clause_name, clause_sql in clauses.items():
                if clause_name != "WHERE":  # Skip WHERE for direct access
                    query += f" {clause_sql}"

            return query

        # Handle ID range selection optimization
        if self._id_range_selection:
            start_id, end_id, inclusive = self._id_range_selection

            # Format record IDs to validate/normalize them (even if variables are unused, we validate here)
            self._format_record_id(start_id)
            self._format_record_id(end_id)

            # Extract just the numeric part for range syntax
            collection_name = getattr(self, "document_class", None)
            if collection_name:
                collection_name = collection_name._get_collection_name()

                # Extract numeric IDs from record IDs
                start_num = (
                    str(start_id).split(":")[-1]
                    if ":" in str(start_id)
                    else str(start_id)
                )
                end_num = (
                    str(end_id).split(":")[-1] if ":" in str(end_id) else str(end_id)
                )

                range_op = "..=" if inclusive else ".."
                query = (
                    f"{select_kw} FROM {escape_identifier(str(collection_name))}:"
                    f"{escape_record_id_part(str(start_num))}{range_op}"
                    f"{escape_record_id_part(str(end_num))}"
                )
            else:
                # Fall back to WHERE clause if we can't determine collection
                return None

            version_clause = self._build_version_clause()
            if version_clause:
                query += f" {version_clause}"

            # Add other clauses (but skip WHERE since we're using direct access)
            clauses = self._build_clauses()
            for clause_name, clause_sql in clauses.items():
                if clause_name != "WHERE":  # Skip WHERE for direct access
                    query += f" {clause_sql}"

            return query

        return None

    def _build_clauses(self) -> Dict[str, str]:
        """Build query clauses from the query parameters.

        This method builds the various clauses for the query string, including
        WHERE, GROUP BY, SPLIT, WITH, ORDER BY, LIMIT, START, and FETCH.

        Returns:
            Dictionary of clause names and their string representations
        """
        clauses = {}

        # Build WHERE clause
        if self.query_parts:
            conditions = self._build_conditions()
            clauses["WHERE"] = f"WHERE {' AND '.join(conditions)}"

        if self.group_by_fields:
            clauses["GROUP BY"] = f"GROUP BY {', '.join(self.group_by_fields)}"
        elif self.group_by_all:
            clauses["GROUP BY"] = "GROUP ALL"

        # Build SPLIT clause
        if self.split_fields:
            clauses["SPLIT"] = f"SPLIT {', '.join(self.split_fields)}"

        # Build WITH clause
        if self._with_index:
            clauses["WITH"] = f"WITH INDEX {self._with_index}"

        # Build ORDER BY clause
        if self.order_by_raw_value:
            clauses["ORDER BY"] = f"ORDER BY {self.order_by_raw_value}"
        elif self.order_by_fields:
            order_parts = [
                f"{escape_identifier(str(f))} {d}" for f, d in self.order_by_fields
            ]
            clauses["ORDER BY"] = f"ORDER BY {', '.join(order_parts)}"
        elif self.order_by_value:
            field, direction = self.order_by_value
            clauses["ORDER BY"] = f"ORDER BY {escape_identifier(str(field))} {direction}"

        # Build LIMIT clause
        if self.limit_value is not None:
            clauses["LIMIT"] = f"LIMIT {self.limit_value}"

        # Build START clause
        if self.start_value is not None:
            clauses["START"] = f"START {self.start_value}"

        # IMPORTANT: In SurrealQL, FETCH must be the last clause
        if self.fetch_fields:
            clauses["FETCH"] = f"FETCH {', '.join(self.fetch_fields)}"

        # Build TIMEOUT clause
        if self.timeout_value:
            clauses["TIMEOUT"] = f"TIMEOUT {self.timeout_value}"

        # Build TEMPFILES clause
        if self.tempfiles_value:
            clauses["TEMPFILES"] = "TEMPFILES"

        # Build EXPLAIN clause
        if self.explain_value:
            if self.explain_full_value:
                clauses["EXPLAIN"] = "EXPLAIN FULL"
            else:
                clauses["EXPLAIN"] = "EXPLAIN"

        return clauses

    def _get_collection_name(self) -> Optional[str]:
        """Get the collection name for this queryset.

        Returns:
            Collection name or None if not available
        """
        document_class = getattr(self, "document_class", None)
        if document_class and hasattr(document_class, "_get_collection_name"):
            return document_class._get_collection_name()
        return getattr(self, "table_name", None)

    def all(self, **kwargs: Any) -> Union[List[Any], Any]:
        """Execute the query and return all results.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Args:
            **kwargs: Additional arguments (e.g. dereference)

        Returns:
            List of results (or an awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.all_sync(**kwargs)

        return self._all_async(**kwargs)

    async def _all_async(self, **kwargs: Any) -> List[Any]:
        """Internal method to execute the query and return all results asynchronously."""
        raise NotImplementedError("Subclasses must implement _all_async or all")

    def all_sync(self, **kwargs: Any) -> List[Any]:
        """Execute the query and return all results synchronously.

        This method must be implemented by subclasses to execute the query
        and return the results.

        Args:
            **kwargs: Additional arguments (e.g. dereference)

        Returns:
            List of results

        Raises:
            NotImplementedError: If not implemented by a subclass
        """
        raise NotImplementedError("Subclasses must implement all_sync")

    def first(self) -> Union[Optional[Any], Any]:
        """Execute the query and return the first result.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Returns:
            The first result or None (or an awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.first_sync()

        return self._first_async()

    async def _first_async(self) -> Optional[Any]:
        """Internal method to execute the query and return the first result asynchronously."""
        self.limit_value = 1
        results = await self.all()
        return results[0] if results else None

    def first_sync(self) -> Optional[Any]:
        """Execute the query and return the first result synchronously.

        This method limits the query to one result and returns the first item
        or None if no results are found.

        Returns:
            The first result or None if no results
        """
        self.limit_value = 1
        results = self.all_sync()
        return results[0] if results else None

    def get(self, **kwargs) -> Union[Any, Any]:
        """Get a single document matching the query.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Args:
            **kwargs: Field names and values to filter by

        Returns:
            The matching document (or an awaitable resolving to it)

        Raises:
            DoesNotExist: If no matching document is found
            MultipleObjectsReturned: If multiple matching documents are found
        """
        # Special handling for ID-based lookup
        if len(kwargs) == 1 and "id" in kwargs:
            id_value = kwargs["id"]
            # If it's already a full record ID (table:id format)
            if isinstance(id_value, str) and ":" in id_value:
                query = f"SELECT * FROM {escape_record_id_str(id_value)}"
            else:
                # Get table name from document class if available
                table_name = getattr(self, "document_class", None)
                if table_name:
                    table_name = table_name._get_collection_name()
                else:
                    table_name = getattr(self, "table_name", None)

                if table_name:
                    query = (
                        f"SELECT * FROM {escape_identifier(str(table_name))}:"
                        f"{escape_record_id_part(str(id_value))}"
                    )
                else:
                    # Fall back to regular filtering if we can't determine the table
                    if not self.connection.is_async():
                        return self._get_with_filters_sync(**kwargs)
                    return self._get_with_filters(**kwargs)

            version_clause = self._build_version_clause()
            if version_clause:
                query += f" {version_clause}"

            # Execution based on connection type
            if not self.connection.is_async():
                exec_connection = self._get_execution_connection(
                    getattr(self, "document_class", None)
                )
                result = exec_connection.client.query(query)
                if not result or not result[0]:
                    raise DoesNotExist(f"Object with ID '{id_value}' does not exist.")
                return result[0][0]
            else:
                return self._get_id_async(query, id_value)

        # For non-ID lookups, use regular filtering
        if not self.connection.is_async():
            return self._get_with_filters_sync(**kwargs)
        return self._get_with_filters(**kwargs)

    async def _get_id_async(self, query: str, id_value: Any) -> Any:
        """Internal async implementation of ID-based get()."""
        exec_connection = self._get_execution_connection(
            getattr(self, "document_class", None)
        )
        result = await exec_connection.client.query(query)
        if not result or not result[0]:
            raise DoesNotExist(f"Object with ID '{id_value}' does not exist.")
        return result[0][0]

    def get_sync(self, **kwargs) -> Any:
        """Get a single document matching the query synchronously.

        This method applies filters and ensures that exactly one document is returned.
        For ID-based lookups, it uses direct record syntax instead of WHERE clause.

        Args:
            **kwargs: Field names and values to filter by

        Returns:
            The matching document

        Raises:
            DoesNotExist: If no matching document is found
            MultipleObjectsReturned: If multiple matching documents are found
        """
        # Special handling for ID-based lookup
        if len(kwargs) == 1 and "id" in kwargs:
            id_value = kwargs["id"]
            # If it's already a full record ID (table:id format)
            if isinstance(id_value, str) and ":" in id_value:
                query = f"SELECT * FROM {escape_record_id_str(id_value)}"
            else:
                # Get table name from document class if available
                table_name = getattr(self, "document_class", None)
                if table_name:
                    table_name = table_name._get_collection_name()
                else:
                    table_name = getattr(self, "table_name", None)

                if table_name:
                    query = (
                        f"SELECT * FROM {escape_identifier(str(table_name))}:"
                        f"{escape_record_id_part(str(id_value))}"
                    )
                else:
                    # Fall back to regular filtering if we can't determine the table
                    return self._get_with_filters_sync(**kwargs)

            version_clause = self._build_version_clause()
            if version_clause:
                query += f" {version_clause}"

            exec_connection = self._get_execution_connection(
                getattr(self, "document_class", None)
            )
            result = exec_connection.client.query(query)
            if not result or not result[0]:
                raise DoesNotExist(f"Object with ID '{id_value}' does not exist.")
            return result[0][0]

        # For non-ID lookups, use regular filtering
        return self._get_with_filters_sync(**kwargs)

    async def _get_with_filters(self, **kwargs) -> Any:
        """Internal method to get a single document using filters asynchronously.

        Args:
            **kwargs: Field names and values to filter by

        Returns:
            The matching document

        Raises:
            DoesNotExist: If no matching document is found
            MultipleObjectsReturned: If multiple matching documents are found
        """
        self.filter(**kwargs)
        self.limit_value = 2  # Get 2 to check for multiple
        results = await self.all()

        if not results:
            raise DoesNotExist("Object matching query does not exist.")
        if len(results) > 1:
            raise MultipleObjectsReturned("Multiple objects returned instead of one")

        return results[0]

    def _get_with_filters_sync(self, **kwargs) -> Any:
        """Internal method to get a single document using filters synchronously.

        Args:
            **kwargs: Field names and values to filter by

        Returns:
            The matching document

        Raises:
            DoesNotExist: If no matching document is found
            MultipleObjectsReturned: If multiple matching documents are found
        """
        self.filter(**kwargs)
        self.limit_value = 2  # Get 2 to check for multiple
        results = self.all_sync()

        if not results:
            raise DoesNotExist("Object matching query does not exist.")
        if len(results) > 1:
            raise MultipleObjectsReturned("Multiple objects returned instead of one")

        return results[0]

    def count(self) -> Union[int, Any]:
        """Count documents matching the query.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Returns:
            Number of matching documents (or an awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.count_sync()

        return self._count_async()

    async def _count_async(self) -> int:
        """Internal method to count documents matching the query asynchronously."""
        raise NotImplementedError("Subclasses must implement _count_async or count")

    def count_sync(self) -> int:
        """Count documents matching the query synchronously.

        This method must be implemented by subclasses to count the number
        of documents matching the query.

        Returns:
            Number of matching documents

        Raises:
            NotImplementedError: If not implemented by a subclass
        """
        raise NotImplementedError("Subclasses must implement count_sync")

    def exists(self) -> Union[bool, Any]:
        """Check if any documents match the query.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Returns:
            True if at least one matching document exists, False otherwise
        """
        if not self.connection.is_async():
            return self.count_sync() > 0
        return self._exists_async()

    async def _exists_async(self) -> bool:
        """Check if any documents match the query asynchronously."""
        count = await self._count_async()
        return count > 0

    def distinct(self, *fields: str) -> "BaseQuerySet":
        """Add DISTINCT to the query, optionally scoped to specific fields.

        Args:
            *fields: Optional field names to make distinct on.
                    If empty, applies DISTINCT to the entire result set.

        Returns:
            A cloned query with DISTINCT applied
        """
        clone = self._clone()
        if fields:
            clone.distinct_value = ", ".join(fields)
        else:
            clone.distinct_value = "*"
        return clone

    def __await__(self):
        """Make the queryset awaitable.

        This method allows the queryset to be used with the await keyword,
        which will execute the query and return all results.

        Returns:
            Awaitable that resolves to the query results
        """
        return self.all().__await__()

    def __aiter__(self):
        """Iterate asynchronously over query results using :meth:`stream`."""
        return self.stream().__aiter__()

    async def stream(
        self, dereference: bool = False, raw: bool = False, **kwargs: Any
    ):
        """Stream query results asynchronously row-by-row."""
        results = await self.all(dereference=dereference, raw=raw, **kwargs)
        for item in results:
            yield item

    def stream_sync(
        self, dereference: bool = False, raw: bool = False, **kwargs: Any
    ):
        """Stream query results synchronously row-by-row."""
        results = self.all_sync(dereference=dereference, raw=raw, **kwargs)
        for item in results:
            yield item

    iterator = stream
    iterator_sync = stream_sync

    def values_list(
        self, *fields: Union[str, Any], flat: bool = False
    ) -> Union[List[Any], Any]:
        """Return query results as a list of tuples, or a flat list when ``flat=True``.

        When ``len(fields) == 1`` and ``flat=True``, uses SurrealDB 3.0's native
        ``SELECT VALUE <field>`` so the server returns scalar values directly.
        """
        if not self.connection.is_async():
            return self.values_list_sync(*fields, flat=flat)
        return self._values_list_async(*fields, flat=flat)

    async def _values_list_async(
        self, *fields: Union[str, Any], flat: bool = False
    ) -> List[Any]:
        if flat and len(fields) > 1:
            raise ValueError(
                "'flat' is not valid when values_list is called with more than one field."
            )
        if flat and not fields:
            raise ValueError("'flat=True' requires specifying a field name.")
        if flat and len(fields) == 1:
            return await self.select_value(fields[0]).all()

        field_names = [
            f.name if hasattr(f, "name") else str(f).strip() for f in fields
        ]
        qs = self._clone()
        if field_names:
            qs.select_fields = [escape_identifier(fn) for fn in field_names]
        rows = await qs.all(raw=True)
        out: List[Any] = []
        for row in rows:
            if isinstance(row, dict):
                if field_names:
                    out.append(tuple(row.get(fn) for fn in field_names))
                else:
                    out.append(tuple(row.values()))
            elif hasattr(row, "__dict__"):
                d = row.__dict__
                if field_names:
                    out.append(tuple(d.get(fn) for fn in field_names))
                else:
                    out.append(tuple(d.values()))
            else:
                out.append((row,))
        return out

    def values_list_sync(
        self, *fields: Union[str, Any], flat: bool = False
    ) -> List[Any]:
        """Synchronous version of :meth:`values_list`."""
        if flat and len(fields) > 1:
            raise ValueError(
                "'flat' is not valid when values_list is called with more than one field."
            )
        if flat and not fields:
            raise ValueError("'flat=True' requires specifying a field name.")
        if flat and len(fields) == 1:
            return self.select_value(fields[0]).all_sync()

        field_names = [
            f.name if hasattr(f, "name") else str(f).strip() for f in fields
        ]
        qs = self._clone()
        if field_names:
            qs.select_fields = [escape_identifier(fn) for fn in field_names]
        rows = qs.all_sync(raw=True)
        out: List[Any] = []
        for row in rows:
            if isinstance(row, dict):
                if field_names:
                    out.append(tuple(row.get(fn) for fn in field_names))
                else:
                    out.append(tuple(row.values()))
            elif hasattr(row, "__dict__"):
                d = row.__dict__
                if field_names:
                    out.append(tuple(d.get(fn) for fn in field_names))
                else:
                    out.append(tuple(d.values()))
            else:
                out.append((row,))
        return out

    def values(self, *fields: Union[str, Any]) -> Union[List[Dict[str, Any]], Any]:
        """Return query results as a list of dictionaries (polyglot sync/async)."""
        if not self.connection.is_async():
            return self.values_sync(*fields)
        return self._values_async(*fields)

    async def _values_async(self, *fields: Union[str, Any]) -> List[Dict[str, Any]]:
        field_names = [
            f.name if hasattr(f, "name") else str(f).strip() for f in fields
        ]
        qs = self._clone()
        if field_names:
            qs.select_fields = [escape_identifier(fn) for fn in field_names]
        rows = await qs.all(raw=True)
        out: List[Dict[str, Any]] = []
        for row in rows:
            if isinstance(row, dict):
                if field_names:
                    out.append({fn: row.get(fn) for fn in field_names})
                else:
                    out.append(dict(row))
            elif hasattr(row, "__dict__"):
                d = row.__dict__
                if field_names:
                    out.append({fn: d.get(fn) for fn in field_names})
                else:
                    out.append(dict(d))
        return out

    def values_sync(self, *fields: Union[str, Any]) -> List[Dict[str, Any]]:
        """Synchronous version of :meth:`values`."""
        field_names = [
            f.name if hasattr(f, "name") else str(f).strip() for f in fields
        ]
        qs = self._clone()
        if field_names:
            qs.select_fields = [escape_identifier(fn) for fn in field_names]
        rows = qs.all_sync(raw=True)
        out: List[Dict[str, Any]] = []
        for row in rows:
            if isinstance(row, dict):
                if field_names:
                    out.append({fn: row.get(fn) for fn in field_names})
                else:
                    out.append(dict(row))
            elif hasattr(row, "__dict__"):
                d = row.__dict__
                if field_names:
                    out.append({fn: d.get(fn) for fn in field_names})
                else:
                    out.append(dict(d))
        return out

    def page(self, number: int, size: int) -> "BaseQuerySet":
        """Set pagination parameters using page number and size.

        This method calculates the appropriate LIMIT and START values
        based on the page number and size, providing a more convenient
        way to paginate results.

        Args:
            number: Page number (1-based, first page is 1)
            size: Number of items per page

        Returns:
            The query set instance for method chaining
        """
        if number < 1:
            raise ValueError("Page number must be 1 or greater")
        if size < 1:
            raise ValueError("Page size must be 1 or greater")

        self.limit_value = size
        self.start_value = (number - 1) * size
        return self

    def paginate(self, page: int, per_page: int) -> Union[PaginationResult, Any]:
        """Get a page of results with pagination metadata.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Args:
            page: The page number (1-based)
            per_page: The number of items per page

        Returns:
            A PaginationResult containing the items and pagination metadata
            (or awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.paginate_sync(page, per_page)

        return self._paginate_async(page, per_page)

    async def _paginate_async(self, page: int, per_page: int) -> PaginationResult:
        """Internal async implementation of paginate()."""
        # Get the total count
        total = await self.count()

        # Get the items for the current page
        items = await self.page(page, per_page).all()

        # Return a PaginationResult
        return PaginationResult(items, page, per_page, total)

    def paginate_sync(self, page: int, per_page: int) -> PaginationResult:
        """Get a page of results with pagination metadata synchronously.

        This method gets a page of results along with metadata about the
        pagination, such as the total number of items, the number of pages,
        and whether there are next or previous pages.

        Args:
            page: The page number (1-based)
            per_page: The number of items per page

        Returns:
            A PaginationResult containing the items and pagination metadata
        """
        # Get the total count
        total = self.count_sync()

        # Get the items for the current page
        items = self.page(page, per_page).all_sync()

        # Return a PaginationResult
        return PaginationResult(items, page, per_page, total)

    def get_raw_query(self) -> str:
        """Get the raw query string without executing it.

        This method builds and returns the query string without executing it.
        It can be used to get the raw query for manual execution or debugging.

        Returns:
            The raw query string
        """
        return self._build_query()

    def aggregate(self):
        """Create an aggregation pipeline from this query.

        This method returns an AggregationPipeline instance that can be used
        to build and execute complex aggregation queries with multiple stages.

        Returns:
            An AggregationPipeline instance for building and executing
            aggregation queries.
        """
        from .aggregation import AggregationPipeline

        return AggregationPipeline(self)

    def _clone(self: T) -> T:
        """Create a new instance of the queryset with the same parameters.

        This method creates a new instance of the same class as the current
        instance and copies all the relevant attributes.

        Returns:
            A new queryset instance with the same parameters
        """
        # Create a new instance of the same class
        if hasattr(self, "document_class"):
            # For QuerySet subclass
            clone = self.__class__(self.document_class, self.connection)
        elif hasattr(self, "table_name"):
            # For SchemalessQuerySet subclass
            clone = self.__class__(self.table_name, self.connection)
        else:
            # For BaseQuerySet or other subclasses
            clone = self.__class__(self.connection)

        # Copy all the query parameters
        clone.query_parts = self.query_parts.copy()
        clone.limit_value = self.limit_value
        clone.start_value = self.start_value
        clone.order_by_value = self.order_by_value
        clone.order_by_fields = self.order_by_fields.copy()
        clone.order_by_raw_value = self.order_by_raw_value
        clone.group_by_fields = self.group_by_fields.copy()
        clone.split_fields = self.split_fields.copy()
        clone.fetch_fields = self.fetch_fields.copy()
        clone._with_index = self._with_index
        clone.select_fields = (
            self.select_fields.copy() if self.select_fields is not None else None
        )
        clone.omit_fields = self.omit_fields.copy()
        clone.timeout_value = self.timeout_value
        clone.tempfiles_value = self.tempfiles_value
        clone.explain_value = self.explain_value
        clone.explain_full_value = self.explain_full_value
        clone.version_value = self.version_value
        clone.version_is_raw = self.version_is_raw
        clone.freshness_mode = self.freshness_mode
        clone.sync_manager = self.sync_manager
        clone.group_by_all = self.group_by_all
        clone.distinct_value = self.distinct_value
        clone._query_params = self._query_params.copy()
        # Copy performance optimization attributes
        clone._bulk_id_selection = self._bulk_id_selection
        clone._id_range_selection = self._id_range_selection
        clone._prefer_direct_access = self._prefer_direct_access
        clone._select_value_field = getattr(self, "_select_value_field", None)
        clone._from_only = getattr(self, "_from_only", False)
        # Copy traversal state
        clone._traversal_path = self._traversal_path
        clone._traversal_unique = self._traversal_unique
        clone._traversal_max_depth = self._traversal_max_depth
        clone._from_traversal_target = getattr(self, "_from_traversal_target", None)
        clone._base_table = getattr(self, "_base_table", None)
        clone._traversal_target_is_model = getattr(
            self, "_traversal_target_is_model", False
        )

        return clone  # type: ignore
