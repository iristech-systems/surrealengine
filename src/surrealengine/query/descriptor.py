from typing import Any, Dict, List, Optional, Type, Union, TYPE_CHECKING

if TYPE_CHECKING:
    from ..reactive import ReactiveQuerySet
from ..context import get_active_connection
from .base import QuerySet
from ..pagination import PaginationResult


class QuerySetDescriptor:
    """Descriptor that provides QuerySet access through Document.objects.

    This class is a descriptor that provides access to a QuerySet through
    the Document.objects attribute. It allows querying documents of a specific
    document class using the Document.objects attribute.

    Attributes:
        owner: The document class that owns this descriptor
        connection: The database connection to use for queries
    """

    def __init__(self) -> None:
        """Initialize a new QuerySetDescriptor."""
        self.owner: Optional[Type] = None
        self.connection: Optional[Any] = None

    def using(self, connection: Any) -> "QuerySet":
        """Create a QuerySet using the specified connection.

        This allows switching connections (e.g. to a RawSurrealConnection)
        directly from the manager.

        Args:
            connection: The connection instance to use.

        Returns:
            A QuerySet using the specified connection.
        """
        return QuerySet(self.owner, connection)

    def __get__(self, obj: Any, owner: Type) -> "QuerySetDescriptor":
        """Get the descriptor for the given owner.

        This method is called when the descriptor is accessed through
        an attribute of a class or instance.

        Args:
            obj: The instance the descriptor is accessed through, or None
            owner: The class the descriptor is accessed through

        Returns:
            The descriptor instance
        """
        self.owner = owner
        # Don't set a default connection here, let each method get the appropriate connection
        self.connection = None
        return self

    def __call__(
        self,
        query=None,
        limit: Optional[int] = None,
        start: Optional[int] = None,
        page: Optional[tuple] = None,
        **kwargs: Any,
    ) -> Union[List[Any], Any]:
        """Allow direct filtering through call syntax.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        Args:
            query: Q object or QueryExpression for complex queries
            limit: Maximum number of results to return (for pagination)
            start: Number of results to skip (for pagination)
            page: Tuple of (page_number, page_size) for pagination
            **kwargs: Field names and values to filter by

        Returns:
            List of matching documents (or awaitable resolving to it)
        """
        # Get the connection (implicit context or default async)
        # Note: We use async_mode=None to allow fallback to sync connection if only sync is available
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        # Apply query object if provided
        if query is not None:
            queryset = queryset.filter(query)

        # Apply filters and pagination
        if kwargs:
            queryset = queryset.filter(**kwargs)

        if page is not None:
            page_number, page_size = page
            queryset = queryset.page(page_number, page_size)
        else:
            if limit is not None:
                queryset = queryset.limit(limit)
            if start is not None:
                queryset = queryset.start(start)

        # Return results using Polyglot dispatch
        if not connection.is_async():
            return queryset.all_sync()
        return queryset.all()

    def call_sync(
        self,
        query=None,
        limit: Optional[int] = None,
        start: Optional[int] = None,
        page: Optional[tuple] = None,
        **kwargs: Any,
    ) -> List[Any]:
        """Allow direct filtering through call syntax synchronously.

        This method allows calling the descriptor directly with filters or query objects
        to query the document class. It supports pagination through limit and start parameters
        or the page parameter.

        Args:
            query: Q object or QueryExpression for complex queries
            limit: Maximum number of results to return (for pagination)
            start: Number of results to skip (for pagination)
            page: Tuple of (page_number, page_size) for pagination
            **kwargs: Field names and values to filter by

        Returns:
            List of matching documents
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        # Apply query object if provided
        if query is not None:
            queryset = queryset.filter(query)

        # Apply filters and pagination
        if kwargs:
            queryset = queryset.filter(**kwargs)

        if page is not None:
            page_number, page_size = page
            queryset = queryset.page(page_number, page_size)
        else:
            if limit is not None:
                queryset = queryset.limit(limit)
            if start is not None:
                queryset = queryset.start(start)

        # Return results
        return queryset.all_sync()

    def get(self, **kwargs: Any) -> Union[Any, Any]:
        """Allow direct get operation.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        Args:
            **kwargs: Field names and values to filter by

        Returns:
            The matching document (or awaitable resolving to it)

        Raises:
            DoesNotExist: If no matching document is found
            MultipleObjectsReturned: If multiple matching documents are found
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        if not connection.is_async():
            return queryset.get_sync(**kwargs)
        return queryset.get(**kwargs)

    def get_sync(self, **kwargs: Any) -> Any:
        """Allow direct get operation asynchronously.

        This method allows getting a single document matching the given filters.

        Args:
            **kwargs: Field names and values to filter by

        Returns:
            The matching document

        Raises:
            DoesNotExist: If no matching document is found
            MultipleObjectsReturned: If multiple matching documents are found
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.get_sync(**kwargs)

    def update(
        self, returning: Optional[str] = None, **kwargs: Any
    ) -> Union[List[Any], Any]:
        """Update all documents in the collection.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        WARNING: This updates ALL documents in the collection if no filters are applied
        (which is always the case when calling objects.update()).

        Args:
            returning: Return policy ('before', 'after', 'diff', or None)
            **kwargs: Field names and values to update

        Returns:
            List of updated documents (or awaitable resolving to it)
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        if not connection.is_async():
            return queryset.update_sync(returning=returning, **kwargs)
        return queryset.update(returning=returning, **kwargs)

    def update_sync(self, returning: Optional[str] = None, **kwargs: Any) -> List[Any]:
        """Update all documents in the collection synchronously.

        WARNING: This updates ALL documents in the collection if no filters are applied
        (which is always the case when calling objects.update()).

        Args:
            returning: Return policy ('before', 'after', 'diff', or None)
            **kwargs: Field names and values to update

        Returns:
            List of updated documents
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.update_sync(returning=returning, **kwargs)

    def delete(self) -> Union[int, Any]:
        """Delete all documents in the collection.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        WARNING: This deletes ALL documents in the collection.

        Returns:
            Number of deleted documents (or awaitable resolving to it)
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        if not connection.is_async():
            return queryset.delete_sync()
        return queryset.delete()

    def delete_sync(self) -> int:
        """Delete all documents in the collection synchronously.

        WARNING: This deletes ALL documents in the collection.

        Returns:
            Number of deleted documents
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.delete_sync()

    def filter(self, query=None, **kwargs: Any) -> QuerySet:
        """Create a QuerySet with filters using the default async connection.

        This method creates a new QuerySet with the given filters using the default async connection.

        Args:
            query: Q object or QueryExpression for complex queries
            **kwargs: Field names and values to filter by

        Returns:
            A QuerySet with the given filters
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.filter(query=query, **kwargs)

    def filter_sync(self, query=None, **kwargs: Any) -> QuerySet:
        """Create a QuerySet with filters using the default sync connection.

        This method creates a new QuerySet with the given filters using the default sync connection.

        Args:
            query: Q object or QueryExpression for complex queries
            **kwargs: Field names and values to filter by

        Returns:
            A QuerySet with the given filters
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.filter(query=query, **kwargs)

    def omit(self, *fields: str) -> QuerySet:
        """Exclude fields from query results."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.omit(*fields)

    def only(self, *fields: str) -> QuerySet:
        """Select only specified fields in query results."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.only(*fields)

    def only_sync(self, *fields: str) -> QuerySet:
        """Select only specified fields using sync connection."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.only(*fields)

    def omit_sync(self, *fields: str) -> QuerySet:
        """Exclude fields from query results using sync connection."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.omit(*fields)

    def timeout(self, duration: Any) -> QuerySet:
        """Set query timeout duration."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.timeout(duration)

    def timeout_sync(self, duration: Any) -> QuerySet:
        """Set query timeout duration using sync connection."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.timeout(duration)

    def freshness(self, mode: str) -> QuerySet:
        """Set freshness routing mode for query execution."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.freshness(mode)

    def freshness_sync(self, mode: str) -> QuerySet:
        """Set freshness routing mode using sync connection."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.freshness(mode)

    def tempfiles(self, value: bool = True) -> QuerySet:
        """Enable or disable temporary files for query execution."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.tempfiles(value)

    def tempfiles_sync(self, value: bool = True) -> QuerySet:
        """Enable or disable tempfiles using sync connection."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.tempfiles(value)

    def with_explain(self, full: bool = False) -> QuerySet:
        """Attach EXPLAIN clause to the query."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.with_explain(full=full)

    def with_explain_sync(self, full: bool = False) -> QuerySet:
        """Attach EXPLAIN clause using sync connection."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.with_explain(full=full)

    def use_direct_access(self) -> QuerySet:
        """Force direct record-id access optimization when possible."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.use_direct_access()

    def use_direct_access_sync(self) -> QuerySet:
        """Force direct access optimization using sync connection."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.use_direct_access()

    def limit(self, value: int) -> QuerySet:
        """Set the maximum number of results to return.

        Args:
            value: Maximum number of results

        Returns:
            A QuerySet with the limit applied
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.limit(value)

    def limit_sync(self, value: int) -> QuerySet:
        """Set the maximum number of results to return using the default sync connection.

        Args:
            value: Maximum number of results

        Returns:
            A QuerySet with the limit applied
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.limit(value)

    def traverse(
        self, path: str, max_depth: Optional[int] = None, unique: bool = True
    ) -> QuerySet:
        """Configure a graph traversal for this query using the default async connection.

        Args:
            path: Arrow path segment(s), e.g. "->likes->user" or "<-follows".
            max_depth: Optional bound for depth.
            unique: When True, deduplicate results via GROUP BY id.

        Returns:
            A QuerySet configured with traversal.
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.traverse(path, max_depth, unique)

    def traverse_sync(
        self, path: str, max_depth: Optional[int] = None, unique: bool = True
    ) -> QuerySet:
        """Configure a graph traversal for this query using the default sync connection.

        Args:
            path: Arrow path segment(s), e.g. "->likes->user" or "<-follows".
            max_depth: Optional bound for depth.
            unique: When True, deduplicate results via GROUP BY id.

        Returns:
            A QuerySet configured with traversal.
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.traverse(path, max_depth, unique)

    def out(self, *targets: Union[str, Type, None]) -> QuerySet:
        """Traverse outgoing edges or nodes using the default connection.

        Args:
            *targets: The relation or document classes/names to traverse to.

        Returns:
            A QuerySet with the traversal appended.
        """
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.out(*targets)

    def out_sync(self, *targets: Union[str, Type, None]) -> QuerySet:
        """Traverse outgoing edges or nodes using the default sync connection.

        Args:
            *targets: The relation or document classes/names to traverse to.

        Returns:
            A QuerySet with the traversal appended.
        """
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.out(*targets)

    def in_(self, *targets: Union[str, Type, None]) -> QuerySet:
        """Traverse incoming edges or nodes using the default connection.

        Args:
            *targets: The relation or document classes/names to traverse from.

        Returns:
            A QuerySet with the traversal appended.
        """
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.in_(*targets)

    def in_sync(self, *targets: Union[str, Type, None]) -> QuerySet:
        """Traverse incoming edges or nodes using the default sync connection.

        Args:
            *targets: The relation or document classes/names to traverse from.

        Returns:
            A QuerySet with the traversal appended.
        """
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.in_(*targets)

    def both(self, *targets: Union[str, Type, None]) -> QuerySet:
        """Traverse both incoming and outgoing edges or nodes using the default connection.

        Args:
            *targets: The relation or document classes/names to traverse.

        Returns:
            A QuerySet with the traversal appended.
        """
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.both(*targets)

    def both_sync(self, *targets: Union[str, Type, None]) -> QuerySet:
        """Traverse both incoming and outgoing edges or nodes using the default sync connection.

        Args:
            *targets: The relation or document classes/names to traverse.

        Returns:
            A QuerySet with the traversal appended.
        """
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.both(*targets)

    def shortest_path(
        self, src: Union[str, Any], dst: Union[str, Any], edge: str
    ) -> QuerySet:
        """Helper for shortest path queries using the default async connection.

        Args:
            src: Source record ID or string
            dst: Destination record ID or string
            edge: Edge name to traverse

        Returns:
            A QuerySet configured for shortest path (if supported).
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.shortest_path(src, dst, edge)

    def shortest_path_sync(
        self, src: Union[str, Any], dst: Union[str, Any], edge: str
    ) -> QuerySet:
        """Helper for shortest path queries using the default sync connection.

        Args:
            src: Source record ID or string
            dst: Destination record ID or string
            edge: Edge name to traverse

        Returns:
            A QuerySet configured for shortest path (if supported).
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.shortest_path(src, dst, edge)

    def search(self, text: str, *fields: Union[str, Any]) -> QuerySet:
        """Perform a full-text search using the @@ operator.

        Args:
            text: The text to search for
            *fields: Optional. Specific fields to search in. Can be field names or Field instances.
        Returns:
            A QuerySet with the search condition
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.search(text, *fields)

    def search_sync(self, text: str, *fields: Union[str, Any]) -> QuerySet:
        """Perform a full-text search using the @@ operator (sync connection).

        Args:
            text: The text to search for
            *fields: Optional. Specific fields to search in. Can be field names or Field instances.
        Returns:
            A QuerySet with the search condition
        """
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.search(text, *fields)

    def search_and(self, text: str, *fields: Union[str, Any]) -> QuerySet:
        """Perform full-text search requiring all terms to match."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.search_and(text, *fields)

    def search_and_sync(self, text: str, *fields: Union[str, Any]) -> QuerySet:
        """Perform full-text search requiring all terms to match (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.search_and(text, *fields)

    def search_or(self, text: str, *fields: Union[str, Any]) -> QuerySet:
        """Perform full-text search where any term can match."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.search_or(text, *fields)

    def search_or_sync(self, text: str, *fields: Union[str, Any]) -> QuerySet:
        """Perform full-text search where any term can match (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.search_or(text, *fields)

    def with_search_score(self, reference: int = 1, alias: str = "score") -> QuerySet:
        """Project `search::score(reference)` in SELECT."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.with_search_score(reference=reference, alias=alias)

    def with_search_score_sync(self, reference: int = 1, alias: str = "score") -> QuerySet:
        """Project `search::score(reference)` in SELECT (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.with_search_score(reference=reference, alias=alias)

    def with_search_highlight(
        self,
        prefix: str = "<b>",
        suffix: str = "</b>",
        reference: int = 1,
        alias: str = "highlight",
    ) -> QuerySet:
        """Project `search::highlight(prefix, suffix, reference)` in SELECT."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.with_search_highlight(
            prefix=prefix,
            suffix=suffix,
            reference=reference,
            alias=alias,
        )

    def with_search_highlight_sync(
        self,
        prefix: str = "<b>",
        suffix: str = "</b>",
        reference: int = 1,
        alias: str = "highlight",
    ) -> QuerySet:
        """Project `search::highlight(prefix, suffix, reference)` in SELECT (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.with_search_highlight(
            prefix=prefix,
            suffix=suffix,
            reference=reference,
            alias=alias,
        )

    def version_at(self, version: Any) -> QuerySet:
        """Apply SELECT VERSION clause for temporal reads."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.version_at(version)

    def version_at_sync(self, version: Any) -> QuerySet:
        """Apply SELECT VERSION clause for temporal reads (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.version_at(version)

    def version_at_raw(self, expression: str) -> QuerySet:
        """Apply raw SELECT VERSION expression (e.g. `time::now()`)."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.version_at_raw(expression)

    def version_at_raw_sync(self, expression: str) -> QuerySet:
        """Apply raw SELECT VERSION expression (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.version_at_raw(expression)

    def semantic_search(
        self,
        field: Union[str, Any],
        vector: Any,
        k: int = 10,
        metric: Optional[str] = None,
        *,
        ef: Optional[int] = None,
        bind_param: Optional[str] = None,
        distance_alias: Optional[str] = None,
        order_by_distance: bool = False,
    ) -> QuerySet:
        """Perform semantic vector search using SurrealQL KNN operator syntax."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.semantic_search(
            field=field,
            vector=vector,
            k=k,
            metric=metric,
            ef=ef,
            bind_param=bind_param,
            distance_alias=distance_alias,
            order_by_distance=order_by_distance,
        )

    def semantic_search_sync(
        self,
        field: Union[str, Any],
        vector: Any,
        k: int = 10,
        metric: Optional[str] = None,
        *,
        ef: Optional[int] = None,
        bind_param: Optional[str] = None,
        distance_alias: Optional[str] = None,
        order_by_distance: bool = False,
    ) -> QuerySet:
        """Perform semantic vector search using SurrealQL KNN operator syntax (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.semantic_search(
            field=field,
            vector=vector,
            k=k,
            metric=metric,
            ef=ef,
            bind_param=bind_param,
            distance_alias=distance_alias,
            order_by_distance=order_by_distance,
        )

    def order_by_knn(
        self,
        field: Union[str, Any],
        vector: Any,
        k: int = 10,
        metric: Optional[str] = None,
    ) -> QuerySet:
        """Order by vector KNN distance with ergonomic ANN syntax."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.order_by_knn(field=field, vector=vector, k=k, metric=metric)

    def order_by_knn_sync(
        self,
        field: Union[str, Any],
        vector: Any,
        k: int = 10,
        metric: Optional[str] = None,
    ) -> QuerySet:
        """Order by vector KNN distance (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.order_by_knn(field=field, vector=vector, k=k, metric=metric)

    def with_vector_similarity(
        self,
        field: Union[str, Any],
        vector: Any,
        alias: str = "similarity",
        metric: str = "COSINE",
    ) -> QuerySet:
        """Project vector similarity score in SELECT list."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.with_vector_similarity(
            field=field, vector=vector, alias=alias, metric=metric
        )

    def with_vector_similarity_sync(
        self,
        field: Union[str, Any],
        vector: Any,
        alias: str = "similarity",
        metric: str = "COSINE",
    ) -> QuerySet:
        """Project vector similarity score (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.with_vector_similarity(
            field=field, vector=vector, alias=alias, metric=metric
        )

    def order_by_raw(self, expression: str) -> QuerySet:
        """Apply raw ORDER BY expression."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.order_by_raw(expression)

    def order_by_raw_sync(self, expression: str) -> QuerySet:
        """Apply raw ORDER BY expression (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.order_by_raw(expression)

    def upsert(self, **kwargs) -> Any:
        """Upsert a document: update if exists, otherwise create.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        Args:
            **kwargs: The data to upsert

        Returns:
            The upserted document (or awaitable resolving to it)
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.upsert(**kwargs)

    def upsert_sync(self, **kwargs) -> Any:
        """Upsert a document synchronously.

        Args:
            **kwargs: The data to upsert

        Returns:
            The upserted document
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.upsert_sync(**kwargs)

    def with_index(self, index: str) -> QuerySet:
        """Use the specified index for the query using the default async connection.

        Args:
            index: Name of the index to use

        Returns:
            A QuerySet with the index applied
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.with_index(index)

    def with_index_sync(self, index: str) -> QuerySet:
        """Use the specified index for the query using the default sync connection.

        Args:
            index: Name of the index to use

        Returns:
            A QuerySet with the index applied
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.with_index(index)

    def no_index(self) -> QuerySet:
        """Do not use any index for the query using the default async connection.

        Returns:
            A QuerySet with the NOINDEX clause applied
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.no_index()

    def no_index_sync(self) -> QuerySet:
        """Do not use any index for the query using the default sync connection.

        Returns:
            A QuerySet with the NOINDEX clause applied
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.no_index()

    def live(self, *args, **kwargs):
        """Subscribe to changes on this table via LIVE queries as an async generator.

        This method delegates to QuerySet.live().

        Returns:
            An async generator yielding LiveEvent objects
        """
        connection = self.connection or get_active_connection(async_mode=True)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.live(*args, **kwargs)

    def start_live(self, *args, **kwargs):
        """Start a LIVE SELECT and return the UUID string.

        Delegates to :meth:`QuerySet.start_live`.  The returned UUID can be
        shared across multiple consumers via :meth:`subscribe_to_live`.
        """
        connection = self.connection or get_active_connection(async_mode=True)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.start_live(*args, **kwargs)

    def subscribe_to_live(self, uuid: str, *args, **kwargs):
        """Attach to a running LIVE query by UUID as an async generator.

        Delegates to :meth:`QuerySet.subscribe_to_live`.
        """
        connection = self.connection or get_active_connection(async_mode=True)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.subscribe_to_live(uuid, *args, **kwargs)

    async def reactive(self) -> "ReactiveQuerySet":
        """Return a ReactiveQuerySet that stays in sync with the database.

        This method initializes a ReactiveQuerySet, which performs an initial fetch
        and then subscribes to live updates to keep the local list current.

        Returns:
            A new ReactiveQuerySet instance.
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return await queryset.reactive()

    def start(self, value: int) -> QuerySet:
        """Set the number of results to skip (for pagination).

        Args:
            value: Number of results to skip

        Returns:
            A QuerySet with the start applied
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.start(value)

    def start_sync(self, value: int) -> QuerySet:
        """Set the number of results to skip (for pagination) using the default sync connection.

        Args:
            value: Number of results to skip

        Returns:
            A QuerySet with the start applied
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.start(value)

    def order_by(
        self,
        field: Union[str, tuple],
        *more: Union[str, tuple],
        direction: str = "ASC",
    ) -> QuerySet:
        """Set one or more fields and directions to order results by."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.order_by(field, *more, direction=direction)

    def order_by_sync(
        self,
        field: Union[str, tuple],
        *more: Union[str, tuple],
        direction: str = "ASC",
    ) -> QuerySet:
        """Set one or more fields and directions to order results by using the default sync connection."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.order_by(field, *more, direction=direction)

    def group_by(self, *fields: str) -> QuerySet:
        """Group the results by the specified fields.

        This method sets the fields to group the results by using the GROUP BY clause.

        Args:
            *fields: Field names to group by

        Returns:
            A QuerySet with the group by applied
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.group_by(*fields)

    def group_by_sync(self, *fields: str) -> QuerySet:
        """Group the results by the specified fields using the default sync connection.

        This method sets the fields to group the results by using the GROUP BY clause.

        Args:
            *fields: Field names to group by

        Returns:
            A QuerySet with the group by applied
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.group_by(*fields)

    def distinct(self, *fields: str) -> QuerySet:
        """Add DISTINCT to the query, optionally scoped to specific fields.

        Args:
            *fields: Optional field names to make distinct on.
                    If empty, applies DISTINCT to the entire result set.

        Returns:
            A QuerySet with DISTINCT applied
        """
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.distinct(*fields)

    def distinct_sync(self, *fields: str) -> QuerySet:
        """Add DISTINCT to the query using the sync connection.

        Args:
            *fields: Optional field names to make distinct on.
        Returns:
            A QuerySet with DISTINCT applied
        """
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.distinct(*fields)

    def split(self, *fields: str) -> QuerySet:
        """Split the results by the specified fields.

        This method sets the fields to split the results by using the SPLIT clause.

        Args:
            *fields: Field names to split by

        Returns:
            A QuerySet with the split applied
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.split(*fields)

    def split_sync(self, *fields: str) -> QuerySet:
        """Split the results by the specified fields using the default sync connection.

        This method sets the fields to split the results by using the SPLIT clause.

        Args:
            *fields: Field names to split by

        Returns:
            A QuerySet with the split applied
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.split(*fields)

    def fetch(self, *fields: str) -> QuerySet:
        """Fetch related records for the specified fields.

        This method sets the fields to fetch related records for using the FETCH clause.

        Args:
            *fields: Field names to fetch related records for

        Returns:
            A QuerySet with the fetch applied
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.fetch(*fields)

    def fetch_sync(self, *fields: str) -> QuerySet:
        """Fetch related records for the specified fields using the default sync connection.

        This method sets the fields to fetch related records for using the FETCH clause.

        Args:
            *fields: Field names to fetch related records for

        Returns:
            A QuerySet with the fetch applied
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.fetch(*fields)

    def to_arrow(self) -> Any:
        """
        Execute the query and return the results as a PyArrow Table.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        Returns:
            pyarrow.Table: The query results (or awaitable resolving to it).
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        if not connection.is_async():
            return queryset.to_arrow_sync()
        return queryset.to_arrow()

    def to_arrow_sync(self) -> Any:
        """Execute query and return results as a PyArrow Table synchronously."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.to_arrow_sync()

    def to_polars(self) -> Any:
        """
        Execute the query and return the results as a Polars DataFrame.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        Returns:
            polars.DataFrame: The query results (or awaitable resolving to it).
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        if not connection.is_async():
            return queryset.to_polars_sync()
        return queryset.to_polars()

    def to_polars_sync(self) -> Any:
        """Execute query and return results as a Polars DataFrame synchronously."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.to_polars_sync()

    def first(self) -> Any:
        """Get the first result from the query.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        Returns:
            The first matching document or None if no matches

        Raises:
            DoesNotExist: If no matching document is found
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        if not connection.is_async():
            return queryset.first_sync()
        return queryset.first()

    def first_sync(self) -> Any:
        """Get the first result from the query synchronously.

        Returns:
            The first matching document or None if no matches

        Raises:
            DoesNotExist: If no matching document is found
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.first_sync()

    def page(self, number: int, size: int) -> QuerySet:
        """Set pagination parameters using page number and size.

        Args:
            number: Page number (1-based, first page is 1)
            size: Number of items per page

        Returns:
            A QuerySet with pagination applied
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=True)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.page(number, size)

    def page_sync(self, number: int, size: int) -> QuerySet:
        """Set pagination parameters using page number and size using the default sync connection.

        Args:
            number: Page number (1-based, first page is 1)
            size: Number of items per page

        Returns:
            A QuerySet with pagination applied
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.page(number, size)

    def paginate(self, page: int, per_page: int) -> Union["PaginationResult", Any]:
        """Get a page of results with pagination metadata.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        Args:
            page: The page number (1-based)
            per_page: The number of items per page

        Returns:
            A PaginationResult containing the items and pagination metadata
            (or awaitable resolving to it)
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        if not connection.is_async():
            return queryset.paginate_sync(page, per_page)
        return queryset.paginate(page, per_page)

    def paginate_sync(self, page: int, per_page: int) -> "PaginationResult":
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
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        # Return the paginated results
        return queryset.paginate_sync(page, per_page)

    def aggregate(self):
        """Create an aggregation pipeline from this query.

        This method returns an AggregationPipeline instance that can be used
        to build and execute complex aggregation queries with multiple stages.

        Returns:
            An AggregationPipeline instance for building and executing
            aggregation queries.
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=True)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.aggregate()

    def aggregate_sync(self):
        """Create an aggregation pipeline from this query using the default sync connection.

        This method returns an AggregationPipeline instance that can be used
        to build and execute complex aggregation queries with multiple stages.

        Returns:
            An AggregationPipeline instance for building and executing
            aggregation queries.
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.aggregate()

    def join(
        self,
        field_name: str,
        target_fields: Optional[List[str]] = None,
        dereference: bool = True,
        dereference_depth: int = 1,
    ) -> Union[List[Any], Any]:
        """Perform a JOIN-like operation on a reference field.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        Args:
            field_name: The name of the reference field to join on
            target_fields: Optional list of fields to select from the target document
            dereference: Whether to dereference references in the joined documents (default: True)
            dereference_depth: Maximum depth of reference resolution (default: 1)

        Returns:
            List of documents with joined data (or awaitable resolving to it)

        Raises:
            ValueError: If the field is not a ReferenceField
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        if not connection.is_async():
            return queryset.join_sync(
                field_name,
                target_fields,
                dereference=dereference,
                dereference_depth=dereference_depth,
            )
        return queryset.join(
            field_name,
            target_fields,
            dereference=dereference,
            dereference_depth=dereference_depth,
        )

    def join_sync(
        self,
        field_name: str,
        target_fields: Optional[List[str]] = None,
        dereference: bool = True,
        dereference_depth: int = 1,
    ) -> List[Any]:
        """Perform a JOIN-like operation on a reference field synchronously.

        This method performs a JOIN-like operation on a reference field by using
        SurrealDB's graph traversal capabilities. It retrieves the referenced documents
        and replaces the reference IDs with the actual documents.

        Args:
            field_name: The name of the reference field to join on
            target_fields: Optional list of fields to select from the target document
            dereference: Whether to dereference references in the joined documents (default: True)
            dereference_depth: Maximum depth of reference resolution (default: 1)

        Returns:
            List of documents with joined data

        Raises:
            ValueError: If the field is not a ReferenceField
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.join_sync(
            field_name,
            target_fields,
            dereference=dereference,
            dereference_depth=dereference_depth,
        )

    def get_many(self, ids: List[Union[str, Any]]) -> QuerySet:
        """Get multiple records by IDs using optimized direct record access.

        This method uses SurrealDB's direct record selection syntax for better
        performance compared to WHERE clause filtering.

        Args:
            ids: List of record IDs (can be strings or other ID types)

        Returns:
            The query set instance configured for direct record access
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=True)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.get_many(ids)

    def get_many_sync(self, ids: List[Union[str, Any]]) -> QuerySet:
        """Get multiple records by IDs using optimized direct record access synchronously.

        Args:
            ids: List of record IDs (can be strings or other ID types)

        Returns:
            The query set instance configured for direct record access
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.get_many(ids)

    def get_range(
        self, start_id: Union[str, Any], end_id: Union[str, Any], inclusive: bool = True
    ) -> QuerySet:
        """Get a range of records by ID using optimized range syntax.

        This method uses SurrealDB's range selection syntax for better
        performance compared to WHERE clause filtering.

        Args:
            start_id: Starting ID of the range
            end_id: Ending ID of the range
            inclusive: Whether the range is inclusive (default: True)

        Returns:
            The query set instance configured for range access
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=True)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.get_range(start_id, end_id, inclusive)

    def get_range_sync(
        self, start_id: Union[str, Any], end_id: Union[str, Any], inclusive: bool = True
    ) -> QuerySet:
        """Get a range of records by ID using optimized range syntax synchronously.

        Args:
            start_id: Starting ID of the range
            end_id: Ending ID of the range
            inclusive: Whether the range is inclusive (default: True)

        Returns:
            The query set instance configured for range access
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.get_range(start_id, end_id, inclusive)

    def bulk_create(
        self,
        documents: List[Any],
        batch_size: int = 1000,
        validate: bool = True,
        return_documents: bool = True,
    ) -> Union[List[Any], int, Any]:
        """Create multiple documents in a single operation.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        Args:
            documents: List of Document instances to create
            batch_size: Number of documents per batch (default: 1000)
            validate: Whether to validate documents (default: True)
            return_documents: Whether to return created documents (default: True)

        Returns:
            List of created documents (or count) - or awaitable resolving to it
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        if not connection.is_async():
            return queryset.bulk_create_sync(
                documents, batch_size, validate, return_documents
            )
        return queryset.bulk_create(documents, batch_size, validate, return_documents)

    def bulk_create_sync(
        self,
        documents: List[Any],
        batch_size: int = 1000,
        validate: bool = True,
        return_documents: bool = True,
    ) -> Union[List[Any], int]:
        """Create multiple documents in a single operation synchronously.

        Args:
            documents: List of Document instances to create
            batch_size: Number of documents per batch (default: 1000)
            validate: Whether to validate documents (default: True)
            return_documents: Whether to return created documents (default: True)

        Returns:
            List of created documents with their IDs set if return_documents=True,
            otherwise returns the count of created documents
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.bulk_create_sync(
            documents, batch_size, validate, return_documents
        )

    def bulk_update(
        self,
        ids: List[Any],
        values: dict,
        *,
        returning: Optional[str] = None,
    ) -> Union[List[Any], Any]:
        """Update multiple documents by their IDs.

        Polyglot method: executes synchronously if the active connection is
        synchronous, otherwise returns an awaitable.

        Args:
            ids: List of document IDs to update.
            values: Dict of field names and values to set.
            returning: Return policy (``'before'``, ``'after'``, ``'diff'``, or None).

        Returns:
            List of updated documents (or awaitable resolving to it).
        """
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.get_many(ids).update(returning=returning, **values)

    def bulk_update_sync(
        self,
        ids: List[Any],
        values: dict,
        *,
        returning: Optional[str] = None,
    ) -> Union[List[Any], Any]:
        """Update multiple documents by their IDs synchronously.

        Args:
            ids: List of document IDs to update.
            values: Dict of field names and values to set.
            returning: Return policy (``'before'``, ``'after'``, ``'diff'``, or None).

        Returns:
            List of updated documents.
        """
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.get_many(ids).update_sync(returning=returning, **values)

    def bulk_delete(
        self,
        ids: List[Any],
    ) -> Union[int, Any]:
        """Delete multiple documents by their IDs.

        Polyglot method: executes synchronously if the active connection is
        synchronous, otherwise returns an awaitable.

        Args:
            ids: List of document IDs to delete.

        Returns:
            Number of deleted documents (or awaitable resolving to it).
        """
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.get_many(ids).delete()

    def bulk_delete_sync(
        self,
        ids: List[Any],
    ) -> Union[int, Any]:
        """Delete multiple documents by their IDs synchronously.

        Args:
            ids: List of document IDs to delete.

        Returns:
            Number of deleted documents.
        """
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.get_many(ids).delete_sync()

    def all(self) -> Union[List[Any], Any]:
        """Execute the query and return all results.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        Returns:
            List of all documents matching any implicit query (or awaitable)
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        if not connection.is_async():
            return queryset.all_sync()
        return queryset.all()

    def all_sync(self) -> List[Any]:
        """Execute the query and return all results synchronously.

        Returns:
            List of all documents matching any implicit query
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.all_sync()

    def count(self) -> Union[int, Any]:
        """Count all documents.

        Polyglot method: executes synchronously if the active connection is synchronous,
        otherwise returns an awaitable.

        Returns:
            Number of documents (or awaitable)
        """
        # Get the connection (implicit context or default async)
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)

        if not connection.is_async():
            return queryset.count_sync()
        return queryset.count()

    def count_sync(self) -> int:
        """Count all documents synchronously.

        Returns:
            Number of documents
        """
        # Get the connection (implicit context or default sync)
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.count_sync()

    def create(self, **kwargs: Any) -> Union[Any, Any]:
        """Create a new document (polyglot sync/async)."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        if not connection.is_async():
            return queryset.create_sync(**kwargs)
        return queryset.create(**kwargs)

    def create_sync(self, **kwargs: Any) -> Any:
        """Create a new document synchronously."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.create_sync(**kwargs)

    def explain(self, full: bool = False) -> Union[List[dict], Any]:
        """Explain query execution plan (polyglot sync/async)."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        if not connection.is_async():
            return queryset.explain_sync(full=full)
        return queryset.explain(full=full)

    def explain_sync(self, full: bool = False) -> List[dict]:
        """Explain query execution plan synchronously."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.explain_sync(full=full)

    def suggest_indexes(self) -> List[str]:
        """Suggest indexes for current query shape."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.suggest_indexes()

    def suggest_indexes_sync(self) -> List[str]:
        """Suggest indexes for current query shape (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.suggest_indexes()

    def where_in(self, source: Any, *more_sources: Any) -> QuerySet:
        """Filter relation edges by ``in`` endpoint(s)."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.where_in(source, *more_sources)

    def where_in_sync(self, source: Any, *more_sources: Any) -> QuerySet:
        """Filter relation edges by ``in`` endpoint(s) (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.where_in(source, *more_sources)

    def where_out(self, target: Any, *more_targets: Any) -> QuerySet:
        """Filter relation edges by ``out`` endpoint(s)."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.where_out(target, *more_targets)

    def where_out_sync(self, target: Any, *more_targets: Any) -> QuerySet:
        """Filter relation edges by ``out`` endpoint(s) (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.where_out(target, *more_targets)

    def where_edge(
        self,
        source: Any = None,
        target: Any = None,
        **attrs: Any,
    ) -> QuerySet:
        """Filter relation edges by ``in``/``out`` endpoints and edge attributes."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.where_edge(source=source, target=target, **attrs)

    def where_edge_sync(
        self,
        source: Any = None,
        target: Any = None,
        **attrs: Any,
    ) -> QuerySet:
        """Filter relation edges by ``in``/``out`` endpoints and edge attributes (sync connection)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.where_edge(source=source, target=target, **attrs)

    def between(
        self,
        source: Any = None,
        target: Any = None,
        **attrs: Any,
    ) -> QuerySet:
        """Alias for :meth:`where_edge`."""
        return self.where_edge(source=source, target=target, **attrs)

    def between_sync(
        self,
        source: Any = None,
        target: Any = None,
        **attrs: Any,
    ) -> QuerySet:
        """Alias for :meth:`where_edge_sync`."""
        return self.where_edge_sync(source=source, target=target, **attrs)

    def exists(self) -> Union[bool, Any]:
        """Return True if at least one document exists in the collection (polyglot)."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        if not connection.is_async():
            return queryset.exists_sync()
        return queryset.exists()

    def exists_sync(self) -> bool:
        """Return True if at least one document exists in the collection synchronously."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.exists_sync()

    def edge_exists(
        self,
        source: Any = None,
        target: Any = None,
        **attrs: Any,
    ) -> Union[bool, Any]:
        """Return True if an edge exists between ``source`` and ``target`` (polyglot)."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        if not connection.is_async():
            return queryset.edge_exists_sync(source=source, target=target, **attrs)
        return queryset.edge_exists(source=source, target=target, **attrs)

    def edge_exists_sync(
        self,
        source: Any = None,
        target: Any = None,
        **attrs: Any,
    ) -> bool:
        """Return True if an edge exists between ``source`` and ``target`` synchronously."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.edge_exists_sync(source=source, target=target, **attrs)

    def get_edge(
        self,
        source: Any = None,
        target: Any = None,
        **attrs: Any,
    ) -> Union[Optional[Any], Any]:
        """Return the first edge between ``source`` and ``target``, or None (polyglot)."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        if not connection.is_async():
            return queryset.get_edge_sync(source=source, target=target, **attrs)
        return queryset.get_edge(source=source, target=target, **attrs)

    def get_edge_sync(
        self,
        source: Any = None,
        target: Any = None,
        **attrs: Any,
    ) -> Optional[Any]:
        """Return the first edge between ``source`` and ``target``, or None synchronously."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.get_edge_sync(source=source, target=target, **attrs)

    def partial_update(
        self,
        record_id: Any,
        data: Optional[dict] = None,
        *,
        mode: str = "set",
        returning: Optional[str] = "after",
        hydrate: bool = True,
        **fields: Any,
    ) -> Union[Any, Any]:
        """Perform a targeted partial update on a single record (polyglot)."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        if not connection.is_async():
            return queryset.partial_update_sync(
                record_id,
                data,
                mode=mode,
                returning=returning,
                hydrate=hydrate,
                **fields,
            )
        return queryset.partial_update(
            record_id,
            data,
            mode=mode,
            returning=returning,
            hydrate=hydrate,
            **fields,
        )

    def partial_update_sync(
        self,
        record_id: Any,
        data: Optional[dict] = None,
        *,
        mode: str = "set",
        returning: Optional[str] = "after",
        hydrate: bool = True,
        **fields: Any,
    ) -> Any:
        """Perform a targeted partial update on a single record synchronously."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.partial_update_sync(
            record_id,
            data,
            mode=mode,
            returning=returning,
            hydrate=hydrate,
            **fields,
        )

    def bind(
        self,
        params: Optional[dict] = None,
        **kw_params: Any,
    ) -> QuerySet:
        """Bind named parameters (`$name`) to a new QuerySet."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.bind(params, **kw_params)

    def bind_sync(
        self,
        params: Optional[dict] = None,
        **kw_params: Any,
    ) -> QuerySet:
        """Bind named parameters (`$name`) to a new sync QuerySet."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.bind(params, **kw_params)

    def where_raw(
        self,
        clause: str,
        params: Optional[dict] = None,
        **kw_params: Any,
    ) -> QuerySet:
        """Append a raw WHERE predicate with optional bound parameters."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.where_raw(clause, params, **kw_params)

    def where_raw_sync(
        self,
        clause: str,
        params: Optional[dict] = None,
        **kw_params: Any,
    ) -> QuerySet:
        """Append a raw WHERE predicate with optional bound parameters (sync)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.where_raw(clause, params, **kw_params)

    def with_traversal(
        self,
        alias: str,
        *hops: Any,
        path: Optional[str] = None,
        direction: str = "out",
        target: Any = None,
        wildcard_fields: bool = True,
    ) -> QuerySet:
        """Project a graph traversal expression in SELECT (`<path> AS <alias>`)."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.with_traversal(
            alias,
            *hops,
            path=path,
            direction=direction,
            target=target,
            wildcard_fields=wildcard_fields,
        )

    def with_traversal_sync(
        self,
        alias: str,
        *hops: Any,
        path: Optional[str] = None,
        direction: str = "out",
        target: Any = None,
        wildcard_fields: bool = True,
    ) -> QuerySet:
        """Project a graph traversal expression in SELECT (sync)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.with_traversal(
            alias,
            *hops,
            path=path,
            direction=direction,
            target=target,
            wildcard_fields=wildcard_fields,
        )

    def project_traversal(
        self,
        alias: str,
        *hops: Any,
        path: Optional[str] = None,
        direction: str = "out",
        target: Any = None,
        wildcard_fields: bool = True,
    ) -> QuerySet:
        """Alias for :meth:`with_traversal`."""
        return self.with_traversal(
            alias,
            *hops,
            path=path,
            direction=direction,
            target=target,
            wildcard_fields=wildcard_fields,
        )

    def project_traversal_sync(
        self,
        alias: str,
        *hops: Any,
        path: Optional[str] = None,
        direction: str = "out",
        target: Any = None,
        wildcard_fields: bool = True,
    ) -> QuerySet:
        """Alias for :meth:`with_traversal_sync`."""
        return self.with_traversal_sync(
            alias,
            *hops,
            path=path,
            direction=direction,
            target=target,
            wildcard_fields=wildcard_fields,
        )

    def project_edge(
        self,
        alias: str,
        edge: Any,
        *,
        direction: str = "out",
        wildcard_fields: bool = True,
    ) -> QuerySet:
        """Project edge records (or nodes) along ``edge`` as ``alias``."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.project_edge(
            alias,
            edge,
            direction=direction,
            wildcard_fields=wildcard_fields,
        )

    def project_edge_sync(
        self,
        alias: str,
        edge: Any,
        *,
        direction: str = "out",
        wildcard_fields: bool = True,
    ) -> QuerySet:
        """Project edge records (or nodes) along ``edge`` as ``alias`` (sync)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.project_edge(
            alias,
            edge,
            direction=direction,
            wildcard_fields=wildcard_fields,
        )

    def traverse_from(
        self,
        start_record: Any,
        *hops: Any,
        path: Optional[str] = None,
        direction: str = "out",
        target_model: Optional[Type] = None,
    ) -> QuerySet:
        """Traverse from a starting record across one or more arrow hops."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.traverse_from(
            start_record,
            *hops,
            path=path,
            direction=direction,
            target_model=target_model,
        )

    def traverse_from_sync(
        self,
        start_record: Any,
        *hops: Any,
        path: Optional[str] = None,
        direction: str = "out",
        target_model: Optional[Type] = None,
    ) -> QuerySet:
        """Traverse from a starting record across one or more arrow hops (sync)."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.traverse_from(
            start_record,
            *hops,
            path=path,
            direction=direction,
            target_model=target_model,
        )

    def distinct_values(self, *fields: str) -> Union[List[Any], Any]:
        """Return distinct field values (polyglot)."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        if not connection.is_async():
            return queryset.distinct_values_sync(*fields)
        return queryset.distinct_values(*fields)

    def distinct_values_sync(self, *fields: str) -> List[Any]:
        """Return distinct field values synchronously."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.distinct_values_sync(*fields)

    def select_value(self, field: Union[str, Any]) -> QuerySet:
        """Select a single field using SurrealQL ``SELECT VALUE <field>``."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.select_value(field)

    def from_only(self, value: bool = True) -> QuerySet:
        """Emit ``FROM ONLY <target>`` in the generated ``SELECT`` statement."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.from_only(value)

    def values_list(
        self, *fields: Union[str, Any], flat: bool = False
    ) -> Union[List[Any], Any]:
        """Return query results as a list of tuples, or a flat list when ``flat=True``."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        if not connection.is_async():
            return queryset.values_list_sync(*fields, flat=flat)
        return queryset.values_list(*fields, flat=flat)

    def values_list_sync(
        self, *fields: Union[str, Any], flat: bool = False
    ) -> List[Any]:
        """Return query results as a list of tuples or flat list synchronously."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.values_list_sync(*fields, flat=flat)

    def values(self, *fields: Union[str, Any]) -> Union[List[Dict[str, Any]], Any]:
        """Return query results as a list of dicts (polyglot)."""
        connection = self.connection or get_active_connection(async_mode=None)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        if not connection.is_async():
            return queryset.values_sync(*fields)
        return queryset.values(*fields)

    def values_sync(self, *fields: Union[str, Any]) -> List[Dict[str, Any]]:
        """Return query results as a list of dicts synchronously."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.values_sync(*fields)

    def stream(self, dereference: bool = False, raw: bool = False, **kwargs: Any):
        """Stream all documents in the collection asynchronously."""
        connection = self.connection or get_active_connection(async_mode=True)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.stream(dereference=dereference, raw=raw, **kwargs)

    def stream_sync(self, dereference: bool = False, raw: bool = False, **kwargs: Any):
        """Stream all documents in the collection synchronously."""
        connection = self.connection or get_active_connection(async_mode=False)
        if self.owner is None:
            raise RuntimeError("QuerySetDescriptor owner not set")
        queryset = QuerySet(self.owner, connection)
        return queryset.stream_sync(dereference=dereference, raw=raw, **kwargs)

    iterator = stream
    iterator_sync = stream_sync
