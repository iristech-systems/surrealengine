from ..base_query import BaseQuerySet
from typing import Any, Dict, List, Optional, Tuple, Type, Union, TYPE_CHECKING, cast
from ..exceptions import MultipleObjectsReturned, DoesNotExist
from ..fields import ReferenceField
from surrealdb import RecordID
import json
import asyncio
import logging
from ..surrealql import (
    escape_identifier,
    escape_literal,
    escape_record_id_str,
    format_traversal_path,
    resolve_record_target,
)

if TYPE_CHECKING:
    from ..query_expressions import Q
    from ..reactive import ReactiveQuerySet

# Set up logging
logger = logging.getLogger(__name__)


def _normalize_query_result(result: Any) -> List[Any]:
    """Unwrap a surrealdb query result to a flat list of rows or values.

    SDK 3.x ``query()`` returns ``list[list[dict]]`` (one inner list per
    statement).  Embedded sync may return a flat ``list[dict]`` directly.
    ``SELECT VALUE`` and ``FROM ONLY`` may return flat scalars or a single dict.
    """
    if result is None:
        return []

    # Fast path: already a list of dicts (embedded sync or FROM ONLY)
    if isinstance(result, list):
        if result and isinstance(result[0], dict):
            return result
        # Slow path: list[list[...]] — take the last list statement result
        for part in reversed(result):
            if isinstance(part, list):
                return part
        non_none = [part for part in result if part is not None]
        if non_none:
            return non_none
        return []

    if isinstance(result, dict):
        return [result]

    return [result]


class _LiveBackpressureQueue(asyncio.Queue):
    """Queue with explicit drop/block behavior for LIVE fanout."""

    def __init__(self, maxsize: int, policy: str) -> None:
        super().__init__(maxsize=max(1, int(maxsize)))
        self.policy = policy
        self.dropped = 0

    def _drop_oldest_and_put_nowait(self, item: Any) -> None:
        try:
            self.get_nowait()
            self.dropped += 1
        except Exception:
            pass
        super().put_nowait(item)

    def put_nowait(self, item: Any) -> None:
        if not self.full():
            super().put_nowait(item)
            return

        if self.policy == "drop_oldest":
            self._drop_oldest_and_put_nowait(item)
            return

        if self.policy == "drop_latest":
            self.dropped += 1
            return

        # `put_nowait` cannot truly block; best-effort fallback is to drop latest
        # while preserving queue stability for external producers.
        self.dropped += 1
        return

    async def put(self, item: Any) -> None:
        if not self.full():
            await super().put(item)
            return

        if self.policy == "drop_oldest":
            self._drop_oldest_and_put_nowait(item)
            return

        if self.policy == "drop_latest":
            self.dropped += 1
            return

        await super().put(item)


class QuerySet(BaseQuerySet):
    """Query builder for SurrealDB.

    This class provides a query builder for document classes with a predefined schema.
    It extends BaseQuerySet to provide methods for querying and manipulating
    documents of a specific document class.

    Attributes:
        document_class: The document class to query
        connection: The database connection to use for queries
    """

    def __init__(self, document_class: Type, connection: Any) -> None:
        """Initialize a new QuerySet.

        Args:
            document_class: The document class to query
            connection: The database connection to use for queries
        """
        super().__init__(connection)
        self.document_class = document_class

    def using(self, connection: Any) -> "QuerySet":
        """Select which database connection to use for this query.

        This allows switching between standard connections (for writes) and
        RawSurrealConnections (for high-performance zero-copy reads).

        Args:
           connection: The connection instance to use.

        Returns:
           A cloned QuerySet using the specified connection.
        """
        clone = self._clone()
        clone.connection = connection
        return clone

    def traverse(
        self, path: str, max_depth: Optional[int] = None, unique: bool = True
    ) -> "QuerySet":
        """Configure a graph traversal for this query.

        Args:
            path: Arrow path segment(s), e.g. "->likes->user" or "<-follows".
            max_depth: Optional bound for depth. For simple single-edge paths we
                will repeat the path up to max_depth. For complex paths this is
                ignored and the path is used as-is. This is a pragmatic workaround
                until SurrealQL exposes native depth quantifiers in arrow paths.
            unique: When True, deduplicate results via GROUP BY id to avoid duplicate rows.

        Returns:
            A cloned QuerySet configured with traversal.
        """
        clone = self._clone()
        # Store as-is; _build_query applies simple bounded expansion
        clone._traversal_path = path
        clone._traversal_unique = bool(unique)
        clone._traversal_max_depth = (
            max_depth if (isinstance(max_depth, int) and max_depth > 0) else None
        )
        return clone

    def out(self, target: Union[str, Type, None] = None, *more_targets: Any) -> "QuerySet":
        """Traverse outgoing edges or nodes (supports single or multi-hop targets).

        Args:
            target: The relation or document class to traverse to, or a string table name.
                   If None, traverses outgoing edges generally (->?).
            *more_targets: Optional additional outgoing hop targets.

        Returns:
            A cloned QuerySet with the traversal appended.
        """
        result = self._append_traversal("->", target)
        for next_target in more_targets:
            result = result._append_traversal("->", next_target)
        return result

    def in_(self, target: Union[str, Type, None] = None, *more_targets: Any) -> "QuerySet":
        """Traverse incoming edges or nodes (supports single or multi-hop targets).

        Args:
            target: The relation or document class to traverse from, or a string table name.
                   If None, traverses incoming edges generally (<-?).
            *more_targets: Optional additional incoming hop targets.

        Returns:
            A cloned QuerySet with the traversal appended.
        """
        result = self._append_traversal("<-", target)
        for next_target in more_targets:
            result = result._append_traversal("<-", next_target)
        return result

    def both(self, target: Union[str, Type, None] = None, *more_targets: Any) -> "QuerySet":
        """Traverse both incoming and outgoing edges or nodes (supports single or multi-hop targets).

        Args:
            target: The relation or document class to traverse, or a string table name.
                   If None, traverses edges generally (<->?).
            *more_targets: Optional additional bidirectional hop targets.

        Returns:
            A cloned QuerySet with the traversal appended.
        """
        result = self._append_traversal("<->", target)
        for next_target in more_targets:
            result = result._append_traversal("<->", next_target)
        return result

    def traverse_from(
        self,
        start_record: Any,
        *hops: Any,
        path: Optional[str] = None,
        direction: str = "out",
        target_model: Optional[Type] = None,
    ) -> "QuerySet":
        """Configure a multi-hop graph traversal starting from ``start_record`` in the ``FROM`` clause.

        Emits ``SELECT * FROM <escaped_start_record><arrow_path> [WHERE ...] [ORDER BY ...] [LIMIT ...]``.
        """
        clone = self._clone()
        escaped_start = resolve_record_target(
            start_record, table=self.document_class._get_collection_name()
        )
        hop_args = (path,) if path is not None and not hops else hops
        formatted_path = format_traversal_path(
            *hop_args, direction=direction, target=target_model
        )
        clone._from_traversal_target = f"{escaped_start}{formatted_path}"
        if target_model is not None and hasattr(target_model, "_get_collection_name"):
            clone.document_class = target_model
            clone._traversal_target_is_model = True
        return clone

    def _append_traversal(
        self, direction: str, target: Union[str, Type, None]
    ) -> "QuerySet":
        """Helper to append a graph traversal step.

        For SurrealQL, graph traversal syntax is:
        - ->edge->node (outbound: traverse through edge to destination node)
        - <-edge<-node (inbound: traverse through edge to source node)
        - <->edge<->node (both directions)

        When a string is given, it's treated as an edge name - we append ->edge->*
        to traverse through the edge to any node type (enables chaining).
        When a model class is given, we use its collection name as destination.
        When None is given, we use ? as wildcard.

        Example chains:
        - .out("follows") -> "->follows->?"
        - .out("follows").out("follows") -> "->follows->?->follows->?"
        - .out("follows").out(User) -> "->follows->?->users"
        """
        clone = self._clone()

        from_target = getattr(clone, "_from_traversal_target", None)
        if from_target:
            if target is None:
                step = "?"
            elif hasattr(target, "_get_collection_name"):
                step = escape_identifier(str(target._get_collection_name()))
                clone.document_class = target
                clone._traversal_target_is_model = True
            elif isinstance(target, (tuple, list)):
                step = format_traversal_path(target, direction=direction)
                if step.startswith(direction):
                    step = step[len(direction):]
            else:
                step = escape_identifier(str(target))

            if from_target.endswith(f"{direction}?"):
                clone._from_traversal_target = from_target[:-1] + step
            else:
                clone._from_traversal_target = from_target + f"{direction}{step}{direction}?"
            return clone

        current_path = getattr(clone, "_traversal_path", "") or ""

        if target is None:
            # Wildcard traversal
            new_step = f"{direction}?"
        elif isinstance(target, (tuple, list)):
            new_step = format_traversal_path(target, direction=direction)
        elif isinstance(target, str):
            if "->" in target or "<-" in target:
                new_step = format_traversal_path(target, direction=direction)
            else:
                safe_edge = escape_identifier(target)
                new_step = f"{direction}{safe_edge}{direction}?"
        elif hasattr(target, "_get_collection_name"):
            # Model class - get its collection name as destination
            step = escape_identifier(str(target._get_collection_name()))
            # Check if current path ends with ->? from a previous edge traversal
            # If so, replace the ? with the actual table name
            if current_path.endswith("->?"):
                clone._traversal_path = current_path[:-1] + step
                if getattr(clone, "_base_table", None) is None:
                    clone._base_table = clone.document_class._get_collection_name()
                clone.document_class = target
                clone._traversal_target_is_model = True
                return clone
            elif current_path.endswith("<-?"):
                clone._traversal_path = current_path[:-1] + step
                if getattr(clone, "_base_table", None) is None:
                    clone._base_table = clone.document_class._get_collection_name()
                clone.document_class = target
                clone._traversal_target_is_model = True
                return clone
            elif current_path.endswith("<->?"):
                clone._traversal_path = current_path[:-1] + step
                if getattr(clone, "_base_table", None) is None:
                    clone._base_table = clone.document_class._get_collection_name()
                clone.document_class = target
                clone._traversal_target_is_model = True
                return clone
            new_step = f"{direction}{step}"
        else:
            step = escape_identifier(str(target))
            new_step = f"{direction}{step}"

        clone._traversal_path = current_path + new_step

        # If target is a model class, update the document class for hydration
        if hasattr(target, "_get_collection_name"):
            if getattr(clone, "_base_table", None) is None:
                clone._base_table = clone.document_class._get_collection_name()
            clone.document_class = target
            clone._traversal_target_is_model = True

        return clone

    def shortest_path(
        self, src: Union[str, RecordID], dst: Union[str, RecordID], edge: str
    ) -> "QuerySet":
        """Configuration for a shortest path query from src to dst.

        This uses the SurrealQL idiom `src.{..+shortest=dst}->edge->dst_table`.

        Args:
            src: Source record ID (e.g. "person:1")
            dst: Destination record ID (e.g. "person:5")
            edge: The edge name to traverse (e.g. "knows")

        Returns:
            A QuerySet filtered to the source record and configured with the shortest path traversal.
        """
        # Ensure we filter to the source record
        qs = cast("QuerySet", self.filter(id=src))

        # Determine destination table for the arrow path
        # If dst is a RecordID, use table_name. If string, parse it.
        if isinstance(dst, RecordID):
            dst_str = escape_record_id_str(dst)
            dst_table = escape_identifier(str(dst.table_name))
        else:
            dst_str = escape_record_id_str(str(dst))
            if ":" in str(dst):
                dst_table = escape_identifier(str(dst).split(":")[0])
            else:
                dst_table = "?"

        # Construct the shortest path idiom
        # Example: id.{..+shortest=person:star}->knows->person
        # We assume 'edge' is the relationship name.
        safe_edge = escape_identifier(str(edge))
        path = f"id.{{..+shortest={dst_str}}}->{safe_edge}->{dst_table}"

        return qs.traverse(path)

    async def start_live(self, connection=None) -> str:
        """Start a LIVE SELECT subscription and return the query UUID.

        Use this together with :meth:`subscribe_to_live` to share one live
        query across multiple consumers (fan-out), so only a single
        ``LIVE SELECT`` is created on the SurrealDB side regardless of how
        many subscribers attach to it.

        Example::

            uuid = await User.objects.start_live()

            # Pass the uuid to multiple consumers:
            async for evt in User.objects.subscribe_to_live(uuid):
                ...  # consumer A

        Args:
            connection: Optional explicit async connection.  Uses the default
                        async connection when omitted.

        Returns:
            The live query UUID as a string.

        Raises:
            NotImplementedError: If the connection doesn't support LIVE queries
                                 (e.g., embedded/mem:// connections).
        """
        if connection is None:
            connection = self.connection
        client = getattr(connection, "client", None)
        if (
            client is None
            or not hasattr(client, "live")
            or not hasattr(client, "subscribe_live")
        ):
            raise NotImplementedError(
                "start_live() requires a WebSocket connection; "
                "embedded connections (mem://, file://, surrealkv://) are not supported."
            )
        table = self.document_class._get_collection_name()
        qid = await client.live(table)
        return str(qid)

    async def subscribe_to_live(
        self,
        uuid: str,
        connection=None,
        *,
        queue_maxsize: int = 1000,
        backpressure_policy: str = "drop_oldest",
    ):
        """Attach to an already-running LIVE query by UUID as an async generator.

        This is the subscriber side of the fan-out pattern.  The live query
        must have been started previously via :meth:`start_live`.  Multiple
        callers may call ``subscribe_to_live(same_uuid)`` and each will
        independently receive every incoming event **without** creating
        additional ``LIVE SELECT`` subscriptions on SurrealDB.

        Example::

            uuid = await User.objects.start_live()

            async def consumer_a():
                async for evt in User.objects.subscribe_to_live(uuid):
                    print("A:", evt)

            async def consumer_b():
                async for evt in User.objects.subscribe_to_live(uuid):
                    print("B:", evt)

            import asyncio
            await asyncio.gather(consumer_a(), consumer_b())

        Args:
            uuid: The live query UUID returned by :meth:`start_live`.
            connection: Optional explicit async connection.

        Yields:
            :class:`~surrealengine.events.LiveEvent` objects (same as
            :meth:`live`).

        Raises:
            NotImplementedError: If the connection doesn't support LIVE queries.
        """
        from ..events import LiveEvent

        if connection is None:
            connection = self.connection
        client = getattr(connection, "client", None)
        if client is None or not hasattr(client, "subscribe_live"):
            raise NotImplementedError(
                "subscribe_to_live() requires a WebSocket connection."
            )

        # Try to hook directly into the SDK's internal live_queues dict to get
        # full payloads (action + result + time).  Same approach as live().
        under = None
        for attr in ("connection", "_connection", "conn", "_conn", "ws"):
            obj = getattr(client, attr, None)
            if obj is not None and hasattr(obj, "live_queues"):
                under = obj
                break
        if under is None and hasattr(client, "live_queues"):
            under = client

        resolved_policy = str(backpressure_policy).strip().lower()
        if resolved_policy not in {"drop_oldest", "drop_latest", "block"}:
            raise ValueError(
                "backpressure_policy must be one of: drop_oldest, drop_latest, block"
            )

        if (
            under is not None
            and hasattr(under, "live_queues")
            and str(uuid) in under.live_queues
        ):
            full_queue = _LiveBackpressureQueue(
                maxsize=max(1, int(queue_maxsize)), policy=resolved_policy
            )
            subscribers = under.live_queues[str(uuid)]
            subscribers.append(full_queue)
            try:
                while True:
                    msg = await full_queue.get()
                    action_str = msg.get("action") or msg.get("event") or "UNKNOWN"
                    data = (
                        msg.get("result") or msg.get("record") or msg.get("data") or msg
                    )
                    ts = msg.get("time") or msg.get("ts")
                    if isinstance(data, dict):
                        record = self.document_class.from_db(data)
                    else:
                        record = data
                    yield LiveEvent(
                        action=str(action_str).upper(),
                        data=data,
                        ts=ts,
                        id=getattr(record, "_data", {}).get("id")
                        if hasattr(record, "_data")
                        else getattr(record, "id", None),
                        document=record,
                    )
            finally:
                try:
                    subscribers.remove(full_queue)
                except Exception:
                    pass

        else:
            # Fallback: use SDK generator (inner result only, no action metadata)
            agen = await client.subscribe_live(uuid)
            try:
                async for msg in agen:
                    if isinstance(msg, dict):
                        record = self.document_class.from_db(msg)
                        yield LiveEvent(
                            action="UNKNOWN",
                            data=msg,
                            ts=None,
                            id=getattr(record, "id", None),
                            document=record,
                        )
            finally:
                if hasattr(agen, "aclose"):
                    try:
                        await agen.aclose()
                    except Exception:
                        pass

    async def live(
        self,
        where: Optional[Union["Q", dict]] = None,
        action: Optional[Union[str, List[str]]] = None,
        *,
        retry_limit: int = 3,
        initial_delay: float = 0.5,
        backoff: float = 2.0,
        queue_maxsize: int = 1000,
        drop_oldest: bool = True,
        backpressure_policy: Optional[str] = None,
    ):
        """Subscribe to changes on this table via LIVE queries as an async generator.

        This method provides real-time updates for table changes using SurrealDB's LIVE
        query functionality. It returns LiveEvent objects for each change (CREATE, UPDATE,
        DELETE) that occurs on the table.

        The underlying implementation uses the surrealdb Async client (websocket). If the
        current connection uses a connection pool client which does not support LIVE, a
        NotImplementedError is raised.

        Args:
            where: Optional filter (Q or dict) applied client-side to incoming events.
                   Only events matching this filter will be yielded.
            action: Optional action filter ('CREATE', 'UPDATE', 'DELETE') or list of actions.
                   Use this to subscribe to specific event types only.
            retry_limit: Number of times to retry subscription on transient errors (default: 3).
            initial_delay: Initial backoff delay in seconds (default: 0.5).
            backoff: Multiplier for exponential backoff (default: 2.0).

        Yields:
            LiveEvent: Typed event objects with the following attributes:
                - action: Event type (CREATE, UPDATE, DELETE)
                - data: Dictionary containing the document fields
                - ts: Optional timestamp of the event
                - id: Optional RecordID of the affected document

        Raises:
            NotImplementedError: If the active connection does not support LIVE queries
                                (e.g., when using connection pooling).

        Example::

            # Subscribe to all user creation events
            async for evt in User.objects.live(action="CREATE"):
                print(f"New user: {evt.id}")
                print(f"Data: {evt.data}")

            # Filter for specific conditions
            async for evt in User.objects.live(where={"status": "active"}, action=["CREATE", "UPDATE"]):
                if evt.is_create:
                    print(f"Active user created: {evt.id}")
                elif evt.is_update:
                    print(f"Active user updated: {evt.id}")
        """
        # Import LiveEvent locally to avoid circular imports during module load
        from ..events import LiveEvent

        # Normalize action filter
        allowed_actions = None
        if action:
            if isinstance(action, str):
                allowed_actions = {action.upper()}
            elif isinstance(action, (list, tuple, set)):
                allowed_actions = {a.upper() for a in action}

        # Ensure async client and availability of live API
        client = getattr(self.connection, "client", None)

        # Create a dedicated connection clone for this LIVE subscription.
        # Cloning also bypasses connection pools — pool clients don't proxy
        # the live API — so the capability check runs against the cloned
        # client, not the (possibly pooled) connection's client.
        dedicated_connection = None
        if hasattr(self.connection, "clone"):
            dedicated_connection = await self.connection.clone()
            await dedicated_connection.connect()
            client = dedicated_connection.client

        # Check if the client supports live queries (must have live_queues)
        if (
            client is None
            or not hasattr(client, "live")
            or not hasattr(client, "subscribe_live")
            or not hasattr(client, "kill")
            or not hasattr(client, "live_queues")
        ):
            raise NotImplementedError(
                "LIVE queries require a WebSocket connection; embedded connections (mem://, file://, surrealkv://) are not currently supported by the SurrealDB Python SDK."
            )

        table = self.document_class._get_collection_name()

        # Prepare optional predicate for client-side filtering
        predicate = None
        if where is not None:
            try:
                from ..query_expressions import Q

                if isinstance(where, dict):
                    q = Q(**where)
                elif isinstance(where, Q):
                    q = where
                else:
                    raise ValueError("where must be a Q or dict")

                # Build a simple predicate using Q.to_conditions semantics
                conditions = q.to_conditions()

                def _eval(record):
                    for field, op, value in conditions:
                        if field == "__raw__":
                            # raw cannot be evaluated here; accept all
                            continue
                        lhs = record.get(field)
                        if op == "=" and lhs != value:
                            return False
                        if op == "!=" and lhs == value:
                            return False
                        if op == ">" and not (lhs is not None and lhs > value):
                            return False
                        if op == "<" and not (lhs is not None and lhs < value):
                            return False
                        if op == ">=" and not (lhs is not None and lhs >= value):
                            return False
                        if op == "<=" and not (lhs is not None and lhs <= value):
                            return False
                        if (
                            op == "IN"
                            and isinstance(value, (list, tuple, set))
                            and lhs not in value
                        ):
                            return False
                        if (
                            op == "NOT IN"
                            and isinstance(value, (list, tuple, set))
                            and lhs in value
                        ):
                            return False
                        if op == "CONTAINS":
                            if isinstance(lhs, str) and isinstance(value, str):
                                if value not in lhs:
                                    return False
                            elif isinstance(lhs, (list, tuple, set)):
                                if value not in lhs:
                                    return False
                            else:
                                return False
                    return True

                predicate = _eval
            except Exception:
                # If anything goes wrong, fallback to no filtering
                predicate = None

        attempt = 0
        delay = initial_delay

        resolved_backpressure = (
            str(backpressure_policy).strip().lower()
            if backpressure_policy is not None
            else ("drop_oldest" if drop_oldest else "block")
        )
        if resolved_backpressure not in {"drop_oldest", "drop_latest", "block"}:
            raise ValueError(
                "backpressure_policy must be one of: drop_oldest, drop_latest, block"
            )

        async def _start_live():
            # returns (uuid, agen or full queue consumer)
            qid = await client.live(table)
            # Try to access underlying connection live_queues to get full event payloads
            candidate_attrs = ("connection", "_connection", "conn", "_conn", "ws")
            under = None
            for attr in candidate_attrs:
                obj = getattr(client, attr, None)
                if obj is not None and hasattr(obj, "live_queues"):
                    under = obj
                    break
            # Some SDK variants may expose live_queues on the client itself
            if under is None and hasattr(client, "live_queues"):
                under = client  # type: ignore
            if under is not None and hasattr(under, "live_queues"):
                import asyncio as _asyncio

                full_queue = _LiveBackpressureQueue(
                    maxsize=max(1, int(queue_maxsize)),
                    policy=resolved_backpressure,
                )
                under.live_queues[str(qid)].append(full_queue)
                return qid, ("queue", full_queue, under)
            # Fallback to SDK generator which yields only the inner 'result'
            agen = await client.subscribe_live(qid)
            return qid, ("agen", agen, None)

        qid = None
        agen = None
        extra = None

        async def _cleanup_current_live_state():
            nonlocal qid, agen, extra
            try:
                if qid is not None:
                    await client.kill(qid)
            except Exception:
                pass

            if agen is not None:
                kind, source = agen
                if kind == "agen" and hasattr(source, "aclose"):
                    try:
                        await source.aclose()
                    except Exception:
                        pass

            if agen is not None and extra is not None:
                # queue mode cleanup: remove our queue subscriber from internal fan-out
                try:
                    kind, source = agen
                    if kind == "queue" and hasattr(extra, "live_queues") and qid is not None:
                        subscribers = extra.live_queues.get(str(qid), [])
                        if source in subscribers:
                            subscribers.remove(source)
                except Exception:
                    pass

            agen = None
            extra = None
            qid = None
        try:
            while True:
                try:
                    if agen is None:
                        qid, packed = await _start_live()
                        kind, source, under = packed
                        agen = (kind, source)
                        extra = under
                        attempt = 0
                        delay = initial_delay
                    kind, source = agen
                    if kind == "queue":
                        # Consume full payloads with action/time/result
                        while True:
                            msg = await source.get()

                            action_str = (
                                msg.get("action") or msg.get("event") or "UNKNOWN"
                            )
                            action_upper = str(action_str).upper()

                            # Filter by action if requested
                            if allowed_actions and action_upper not in allowed_actions:
                                continue

                            data = (
                                msg.get("result")
                                or msg.get("record")
                                or msg.get("data")
                                or msg
                            )
                            ts = msg.get("time") or msg.get("ts")

                            if predicate is None or (
                                isinstance(data, dict) and predicate(data)
                            ):
                                # Parse timestamp if possible
                                ts_val = ts

                                # Convert ID to RecordID if possible
                                id_val = None
                                if isinstance(data, dict) and "id" in data:
                                    try:
                                        raw_id = str(data["id"])
                                        if ":" in raw_id:
                                            tb, rid = raw_id.split(":", 1)
                                            id_val = RecordID(tb, rid)
                                        else:
                                            # Fallback or keep as None?
                                            # If we can't parse it, we can't create a valid RecordID
                                            pass
                                    except Exception:
                                        pass

                                if isinstance(data, dict):
                                    doc_inst = self.document_class.from_db(data)
                                else:
                                    doc_inst = data

                                yield LiveEvent(
                                    action=action_upper,
                                    data=data,
                                    ts=ts_val,
                                    id=id_val,
                                    document=doc_inst,
                                )
                    else:
                        # agen path: yields only inner result; no metadata available
                        async for msg in source:
                            data = (
                                msg.get("result")
                                or msg.get("record")
                                or msg.get("data")
                                or msg
                            )
                            # Heuristic: if payload has only 'id', treat as DELETE; else as UPSERT (CREATE/UPDATE)
                            inferred_action = "UNKNOWN"
                            if isinstance(data, dict):
                                keys = [k for k in data.keys()]
                                if len(keys) == 1 and keys[0] == "id":
                                    inferred_action = "DELETE"
                                else:
                                    inferred_action = "UPSERT"

                            # Filter by action if requested
                            if allowed_actions:
                                # Start with inferred action match
                                match = False
                                if inferred_action in allowed_actions:
                                    match = True
                                # If allowed contains CREATE or UPDATE and we have UPSERT, allow it
                                elif inferred_action == "UPSERT" and (
                                    "CREATE" in allowed_actions
                                    or "UPDATE" in allowed_actions
                                ):
                                    match = True

                                if not match:
                                    continue

                            if predicate is None or (
                                isinstance(data, dict) and predicate(data)
                            ):
                                # Convert ID to RecordID if possible
                                id_val = None
                                if isinstance(data, dict) and "id" in data:
                                    try:
                                        raw_id = str(data["id"])
                                        if ":" in raw_id:
                                            tb, rid = raw_id.split(":", 1)
                                            id_val = RecordID(tb, rid)
                                        else:
                                            pass
                                    except Exception:
                                        pass

                                if isinstance(data, dict):
                                    doc_inst = self.document_class.from_db(data)
                                else:
                                    doc_inst = data

                                yield LiveEvent(
                                    action=inferred_action,
                                    data=data,
                                    ts=None,
                                    id=id_val,
                                    document=doc_inst,
                                )
                    agen = None
                except asyncio.CancelledError:
                    # Graceful cancellation; cleanup below
                    raise
                except Exception:
                    await _cleanup_current_live_state()
                    attempt += 1
                    if attempt > retry_limit:
                        raise
                    # Exponential backoff
                    await asyncio.sleep(delay)
                    delay *= backoff
                    if dedicated_connection:
                        try:
                            await dedicated_connection.disconnect()
                        except Exception:
                            pass
                        try:
                            await dedicated_connection.connect()
                            client = dedicated_connection.client
                        except Exception:
                            pass
        finally:
            await _cleanup_current_live_state()
            # Cleanup the dedicated cloned connection
            if dedicated_connection:
                try:
                    await dedicated_connection.disconnect()
                except Exception:
                    pass

    def join(
        self,
        field_name: str,
        target_fields: Optional[List[str]] = None,
        dereference: bool = True,
        dereference_depth: int = 1,
    ) -> Union[List[Any], Any]:
        """Perform a JOIN-like operation on a reference field using FETCH.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Args:
            field_name: The name of the reference field to join on
            target_fields: Optional list of fields to select from the target document
            dereference: Whether to dereference references in the joined documents (default: True)
            dereference_depth: Maximum depth of reference resolution (default: 1)

        Returns:
            List of documents with joined data (or awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.join_sync(
                field_name,
                target_fields,
                dereference=dereference,
                dereference_depth=dereference_depth,
            )

        return self._join_async(
            field_name,
            target_fields,
            dereference=dereference,
            dereference_depth=dereference_depth,
        )

    async def _join_async(
        self,
        field_name: str,
        target_fields: Optional[List[str]] = None,
        dereference: bool = True,
        dereference_depth: int = 1,
    ) -> List[Any]:
        """Internal async implementation of join()."""
        # Ensure field_name is a ReferenceField
        field = self.document_class._fields.get(field_name)
        if not field or not isinstance(field, ReferenceField):
            raise ValueError(f"{field_name} is not a ReferenceField")

        if not dereference:
            # If no dereferencing needed, just return regular results
            return await self.all()

        # Use FETCH to join in a single query
        queryset = self._clone()
        queryset.fetch_fields.append(field_name)

        try:
            documents = await queryset.all()

            # If dereference_depth > 1, recursively resolve deeper references
            if dereference_depth > 1:
                for doc in documents:
                    referenced_doc = getattr(doc, field_name, None)
                    if referenced_doc and hasattr(referenced_doc, "resolve_references"):
                        await referenced_doc.resolve_references(
                            depth=dereference_depth - 1
                        )

            return documents
        except Exception:
            # Fall back to manual resolution if FETCH fails
            documents = await self.all()
            target_document_class = field.document_type

            for doc in documents:
                if getattr(doc, field_name, None):
                    ref_value = getattr(doc, field_name)
                    ref_id = None

                    if isinstance(ref_value, str) and ":" in ref_value:
                        ref_id = ref_value
                    elif hasattr(ref_value, "id"):
                        ref_id = ref_value.id

                    if ref_id:
                        referenced_doc = await target_document_class.get(
                            id=ref_id,
                            dereference=dereference,
                            dereference_depth=dereference_depth,
                        )
                        setattr(doc, field_name, referenced_doc)

            return documents

    def join_sync(
        self,
        field_name: str,
        target_fields: Optional[List[str]] = None,
        dereference: bool = True,
        dereference_depth: int = 1,
    ) -> List[Any]:
        """Perform a JOIN-like operation on a reference field synchronously using FETCH.

        This method performs a JOIN-like operation on a reference field by using
        SurrealDB's FETCH clause to efficiently resolve references in a single query.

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
        # Ensure field_name is a ReferenceField
        field = self.document_class._fields.get(field_name)
        if not field or not isinstance(field, ReferenceField):
            raise ValueError(f"{field_name} is not a ReferenceField")

        if not dereference:
            # If no dereferencing needed, just return regular results
            return self.all_sync()

        # Use FETCH to join in a single query
        queryset = self._clone()
        queryset.fetch_fields.append(field_name)

        try:
            documents = queryset.all_sync()

            # If dereference_depth > 1, recursively resolve deeper references
            if dereference_depth > 1:
                for doc in documents:
                    referenced_doc = getattr(doc, field_name, None)
                    if referenced_doc and hasattr(
                        referenced_doc, "resolve_references_sync"
                    ):
                        referenced_doc.resolve_references_sync(
                            depth=dereference_depth - 1
                        )

            return documents
        except Exception:
            # Fall back to manual resolution if FETCH fails
            documents = self.all_sync()
            target_document_class = field.document_type

            for doc in documents:
                if getattr(doc, field_name, None):
                    ref_value = getattr(doc, field_name)
                    ref_id = None

                    if isinstance(ref_value, str) and ":" in ref_value:
                        ref_id = ref_value
                    elif hasattr(ref_value, "id"):
                        ref_id = ref_value.id

                    if ref_id:
                        referenced_doc = target_document_class.get_sync(
                            id=ref_id,
                            dereference=dereference,
                            dereference_depth=dereference_depth,
                        )
                        setattr(doc, field_name, referenced_doc)

            return documents

    def _exec_query_sync(self, conn_or_sql: Any, sql: Optional[str] = None) -> Any:
        if sql is None:
            sql_str = str(conn_or_sql)
            conn = self._get_execution_connection(self.document_class)
        else:
            conn = conn_or_sql
            sql_str = sql
        if getattr(self, "_query_params", None):
            return conn.client.query(sql_str, self._query_params)
        return conn.client.query(sql_str)

    async def _exec_query_async(self, conn_or_sql: Any, sql: Optional[str] = None) -> Any:
        if sql is None:
            sql_str = str(conn_or_sql)
            conn = self._get_execution_connection(self.document_class)
        else:
            conn = conn_or_sql
            sql_str = sql
        if getattr(self, "_query_params", None):
            return await conn.client.query(sql_str, self._query_params)
        return await conn.client.query(sql_str)

    def _has_partial_projection(self) -> bool:
        """True if the query projects a subset of fields rather than whole rows.

        Partial rows must be passed to ``from_db(..., partial=True)`` so missing
        required fields don't fail validation. This is the case for explicit
        ``.select(...)`` and also for ``GROUP BY`` or field-level ``DISTINCT``,
        which on SurrealDB 3.x project the grouped/distinct fields instead of ``*``.
        """
        distinct_val = getattr(self, "distinct_value", None)
        return (
            self.select_fields is not None
            or bool(self.group_by_fields)
            or bool(distinct_val and distinct_val != "*")
        )

    def _build_query(self) -> str:
        """Build the query string with performance optimizations.

        This method builds the query string for the document class query.
        It automatically uses optimized direct record access when possible.

        Returns:
            The optimized query string
        """
        # Try to build optimized direct record access query first
        optimized_query = self._build_direct_record_query()
        if optimized_query:
            return optimized_query

        # Fall back to regular query building
        # SurrealQL does not support SQL-style SELECT DISTINCT for full rows.
        from_traversal_target = getattr(self, "_from_traversal_target", None)
        from_part = (
            getattr(self, "_base_table", None)
            or self.document_class._get_collection_name()
        )

        # If traversal is configured, render it in the SELECT projection, not in FROM
        traversal = getattr(self, "_traversal_path", None)
        distinct_val: Optional[str] = getattr(self, "distinct_value", None)
        distinct_fields: List[str] = []
        if distinct_val and distinct_val != "*" and not traversal:
            distinct_fields = [
                escape_identifier(f.strip())
                for f in distinct_val.split(",")
                if f.strip()
            ]

        select_val_kw = self._format_select_value_expr()
        if select_val_kw:
            select_keyword = select_val_kw
        elif traversal and not from_traversal_target:
            max_depth = getattr(self, "_traversal_max_depth", None)
            if max_depth and max_depth > 1:
                simple = traversal.strip()
                if simple.count("->") + simple.count("<-") == 1 and (" " not in simple):
                    traversal_to_use = simple * max_depth
                else:
                    traversal_to_use = simple
            else:
                traversal_to_use = traversal.strip()
            # Must select ID to allow mapping results back to objects/identifying rows
            # Use .* to force fetching all fields of the target node
            select_keyword = f"SELECT id, {traversal_to_use}.* AS traversed"
        elif distinct_fields:
            select_keyword = f"SELECT {', '.join(distinct_fields)}"
        elif self.select_fields:
            select_keyword = f"SELECT {', '.join(self.select_fields)}"
        elif self.group_by_fields:
            # SurrealDB 3.x rejects `SELECT *` combined with GROUP BY:
            #   "Incorrect selector for aggregate selection, expression `*`
            #    within selector cannot be aggregated in a group."
            # Project the grouped fields instead, matching SQL GROUP BY semantics.
            select_keyword = f"SELECT {', '.join(self.group_by_fields)}"
        elif self.group_by_all:
            raise ValueError(
                "group_by(all=True) requires an explicit projection on SurrealDB 3.x. "
                "`SELECT * ... GROUP ALL` is rejected by the server. Add an aggregate "
                "projection, e.g. .only('count() AS total').group_by(all=True)."
            )
        else:
            select_keyword = "SELECT *"

        # Build OMIT clause
        if self.omit_fields and not select_val_kw:
            select_keyword += f" OMIT {', '.join(self.omit_fields)}"

        from_target_sql = (
            from_traversal_target
            if from_traversal_target
            else escape_identifier(str(from_part))
        )
        from_kw = "FROM ONLY" if getattr(self, "_from_only", False) else "FROM"
        select_query = f"{select_keyword} {from_kw} {from_target_sql}"

        version_clause = self._build_version_clause()
        if version_clause:
            select_query += f" {version_clause}"

        if self.query_parts:
            conditions = self._build_conditions()
            select_query += f" WHERE {' AND '.join(conditions)}"

        # Add other clauses from _build_clauses
        clauses = self._build_clauses()
        if (
            getattr(self, "_from_only", False)
            and "LIMIT" not in clauses
            and not from_traversal_target
            and ":" not in str(from_part)
        ):
            clauses["LIMIT"] = "LIMIT 1"

        # On SurrealDB 3.x, field-level DISTINCT is executed via GROUP BY <fields>
        if distinct_fields and "GROUP BY" not in clauses:
            clauses = {
                "GROUP BY": f"GROUP BY {', '.join(distinct_fields)}",
                **clauses,
            }

        # Auto-fetch traversal alias ensuring hydration
        if traversal:
            fetch_clause = clauses.get("FETCH")
            if fetch_clause:
                if "traversed" not in fetch_clause:
                    clauses["FETCH"] = f"{fetch_clause}, traversed"
            else:
                clauses["FETCH"] = "FETCH traversed"

        # Note: GROUP BY id for traversal deduplication can change result shapes in SurrealDB.
        # To keep traversal results straightforward, we do not auto-inject GROUP BY here.

        for clause_name, clause_sql in clauses.items():
            if clause_name != "WHERE":  # WHERE clause is already handled
                select_query += f" {clause_sql}"

        return select_query

    def to_arrow(self) -> Any:
        """
        Execute the query and return the results as a PyArrow Table.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Returns:
            pyarrow.Table: The query results (or awaitable resolving to it).
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.to_arrow_sync()

        return self._to_arrow_async()

    async def _to_arrow_async(self) -> Any:
        """Internal async implementation of to_arrow()."""
        try:
            import pyarrow as pa
        except ImportError:
            raise ImportError("pyarrow is required for to_arrow()")

        query = self._build_query()
        exec_connection = self._get_execution_connection(self.document_class)

        # Check for optimized Raw Connection (Level 3 Zero-Copy)
        if hasattr(exec_connection, "query_arrow"):
            result = await exec_connection.query_arrow(query)
            if result:
                return result
            return pa.Table.from_pylist([])

        # Fallback to standard SDK (Level 1 Zero-Copy / ODM Bypass)
        results = await self._exec_query_async(exec_connection, query)

        rows = _normalize_query_result(results)
        if not rows:
            return pa.Table.from_pylist([])

        # Normalize RecordID objects for Arrow conversion
        normalized_rows = []
        for row in rows:
            if isinstance(row, dict):
                normalized_row = {}
                for k, v in row.items():
                    normalized_row[k] = str(v) if isinstance(v, RecordID) else v
                normalized_rows.append(normalized_row)
            else:
                normalized_rows.append(row)

        return pa.Table.from_pylist(normalized_rows)

    def to_arrow_sync(self) -> Any:
        """Execute the query and return the results as a PyArrow Table synchronously."""
        try:
            import pyarrow as pa
        except ImportError:
            raise ImportError("pyarrow is required for to_arrow()")

        query = self._build_query()
        exec_connection = self._get_execution_connection(self.document_class)
        results = self._exec_query_sync(exec_connection, query)

        rows = _normalize_query_result(results)
        if not rows:
            return pa.Table.from_pylist([])

        # Normalize RecordID objects for Arrow conversion
        normalized_rows = []
        for row in rows:
            if isinstance(row, dict):
                normalized_row = {}
                for k, v in row.items():
                    normalized_row[k] = str(v) if isinstance(v, RecordID) else v
                normalized_rows.append(normalized_row)
            else:
                normalized_rows.append(row)

        return pa.Table.from_pylist(normalized_rows)

    def to_polars(self) -> Any:
        """
        Execute the query and return the results as a Polars DataFrame.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Returns:
            polars.DataFrame: The query results (or awaitable resolving to it).
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.to_polars_sync()

        return self._to_polars_async()

    async def _to_polars_async(self) -> Any:
        """Internal async implementation of to_polars()."""
        try:
            import polars as pl
        except ImportError:
            raise ImportError("polars is required for to_polars()")

        arrow_table = await self.to_arrow()
        return pl.from_arrow(arrow_table)

    def to_polars_sync(self) -> Any:
        """Execute the query and return the results as a Polars DataFrame synchronously."""
        try:
            import polars as pl
        except ImportError:
            raise ImportError("polars is required for to_polars()")

        arrow_table = self.to_arrow_sync()
        return pl.from_arrow(arrow_table)

    @staticmethod
    def _deduplicate_rows(rows: List[Any]) -> List[Any]:
        seen: set = set()
        deduped: List[Any] = []
        for row in rows:
            if isinstance(row, dict) and "id" in row and row["id"] is not None:
                key = ("id", str(row["id"]))
            else:
                try:
                    key = ("json", json.dumps(row, sort_keys=True, default=str))
                except Exception:
                    key = ("repr", repr(row))
            if key not in seen:
                seen.add(key)
                deduped.append(row)
        return deduped

    def all(self, dereference: bool = False, **kwargs: Any) -> Union[List[Any], Any]:  # type: ignore[override]
        """Execute the query and return all results.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Args:
            dereference: Whether to dereference references (default: False)
            **kwargs: Additional arguments for compatibility

        Returns:
            List of document instances (or an awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.all_sync(dereference=dereference, **kwargs)

        return self._all_async(dereference=dereference, **kwargs)

    async def _all_async(self, dereference: bool = False, **kwargs: Any) -> List[Any]:
        """Internal async implementation of all()."""
        query = self._build_query()
        exec_connection = self._get_execution_connection(self.document_class)
        results = await self._exec_query_async(exec_connection, query)

        rows = _normalize_query_result(results)
        if not rows:
            return []

        # If this is a traversal query, return raw rows unless we're targeting a model
        if getattr(self, "_traversal_path", None):
            # Extract and flatten traversal results
            traversed_rows = []
            for row in rows:
                if "traversed" in row:
                    val = row["traversed"]
                    if isinstance(val, list):
                        traversed_rows.extend(val)
                    elif val:
                        traversed_rows.append(val)
            rows = traversed_rows

            if getattr(self, "_traversal_unique", False):
                rows = self._deduplicate_rows(rows)

            if not getattr(self, "_traversal_target_is_model", False):
                return rows

        if getattr(self, "distinct_value", None) == "*":
            rows = self._deduplicate_rows(rows)

        if (
            kwargs.get("raw")
            or getattr(self, "_select_value_field", None)
            or (
                getattr(self, "_from_traversal_target", None)
                and kwargs.get("hydrate") is False
            )
        ):
            return rows

        is_partial = self._has_partial_projection()
        processed_results = []
        for doc in rows:
            try:
                processed_results.append(
                    self.document_class.from_db(
                        doc, dereference=dereference, partial=is_partial
                    )
                )
            except Exception:
                if getattr(self, "_from_traversal_target", None):
                    processed_results.append(doc)
                else:
                    raise
        return processed_results

    def all_sync(self, dereference: bool = False, **kwargs: Any) -> List[Any]:
        """Execute the query and return all results synchronously.

        This method builds and executes the query, then converts the results
        to instances of the document class.

        Args:
            dereference: Whether to dereference references (default: False)
            **kwargs: Additional arguments for compatibility

        Returns:
            List of document instances
        """
        query = self._build_query()
        exec_connection = self._get_execution_connection(self.document_class)
        results = self._exec_query_sync(exec_connection, query)

        rows = _normalize_query_result(results)
        if not rows:
            return []

        # If this is a traversal query, return raw rows unless we're targeting a model
        if getattr(self, "_traversal_path", None):
            # Extract and flatten traversal results
            traversed_rows = []
            for row in rows:
                if "traversed" in row:
                    val = row["traversed"]
                    if isinstance(val, list):
                        traversed_rows.extend(val)
                    elif val:
                        traversed_rows.append(val)
            rows = traversed_rows

            if getattr(self, "_traversal_unique", False):
                rows = self._deduplicate_rows(rows)

            if not getattr(self, "_traversal_target_is_model", False):
                return rows

        if getattr(self, "distinct_value", None) == "*":
            rows = self._deduplicate_rows(rows)

        if (
            kwargs.get("raw")
            or getattr(self, "_select_value_field", None)
            or (
                getattr(self, "_from_traversal_target", None)
                and kwargs.get("hydrate") is False
            )
        ):
            return rows

        is_partial = self._has_partial_projection()
        processed_results = []
        for doc in rows:
            try:
                processed_results.append(
                    self.document_class.from_db(
                        doc, dereference=dereference, partial=is_partial
                    )
                )
            except Exception:
                if getattr(self, "_from_traversal_target", None):
                    processed_results.append(doc)
                else:
                    raise
        return processed_results

    def _hydrate_stream_row(
        self,
        row: Any,
        *,
        dereference: bool = False,
        raw: bool = False,
        is_partial: bool = False,
    ) -> Any:
        if (
            raw
            or getattr(self, "_select_value_field", None)
            or not isinstance(row, dict)
        ):
            return row
        try:
            return self.document_class.from_db(
                row, dereference=dereference, partial=is_partial
            )
        except Exception:
            if getattr(self, "_from_traversal_target", None):
                return row
            raise

    async def stream(
        self, dereference: bool = False, raw: bool = False, **kwargs: Any
    ):
        """Stream query results asynchronously row-by-row using SDK 3.0.0 ``rows()``.

        Automatically cancels the server stream when the caller breaks out of the
        ``async for`` loop early.
        """
        if getattr(self, "_traversal_path", None) or getattr(
            self, "distinct_value", None
        ) == "*":
            for item in await self._all_async(dereference=dereference, raw=raw, **kwargs):
                yield item
            return

        query = self._build_query()
        exec_connection = self._get_execution_connection(self.document_class)
        params = getattr(self, "_query_params", None) or None
        is_partial = self._has_partial_projection()

        client = getattr(exec_connection, "client", None)
        if client is not None and hasattr(client, "query_stream"):
            stream_cm = client.query_stream(query, params)
            async with stream_cm as rows_iter:
                async for row in rows_iter:
                    if row is None and getattr(self, "_from_only", False):
                        continue
                    yield self._hydrate_stream_row(
                        row,
                        dereference=dereference,
                        raw=raw,
                        is_partial=is_partial,
                    )
            return

        for item in await self._all_async(dereference=dereference, raw=raw, **kwargs):
            yield item

    def stream_sync(
        self, dereference: bool = False, raw: bool = False, **kwargs: Any
    ):
        """Stream query results synchronously row-by-row using SDK 3.0.0 ``rows()``.

        Automatically closes the stream when the caller breaks out of the ``for``
        loop early.
        """
        if getattr(self, "_traversal_path", None) or getattr(
            self, "distinct_value", None
        ) == "*":
            for item in self.all_sync(dereference=dereference, raw=raw, **kwargs):
                yield item
            return

        query = self._build_query()
        exec_connection = self._get_execution_connection(self.document_class)
        params = getattr(self, "_query_params", None) or None
        is_partial = self._has_partial_projection()

        client = getattr(exec_connection, "client", None)
        if client is not None and hasattr(client, "query_stream"):
            stream_cm = client.query_stream(query, params)
            with stream_cm as rows_iter:
                for row in rows_iter:
                    if row is None and getattr(self, "_from_only", False):
                        continue
                    yield self._hydrate_stream_row(
                        row,
                        dereference=dereference,
                        raw=raw,
                        is_partial=is_partial,
                    )
            return

        for item in self.all_sync(dereference=dereference, raw=raw, **kwargs):
            yield item

    iterator = stream
    iterator_sync = stream_sync

    def distinct_values(self, field: str) -> Union[List[Any], Any]:
        """Return a flat list of distinct values for ``field`` (polyglot sync/async)."""
        if not self.connection.is_async():
            return self.distinct_values_sync(field)
        return self._distinct_values_async(field)

    async def _distinct_values_async(self, field: str) -> List[Any]:
        field_name = field.name if hasattr(field, "name") else str(field).strip()
        qs = self.distinct(field_name)
        query = qs._build_query()
        exec_connection = qs._get_execution_connection(self.document_class)
        result = await qs._exec_query_async(exec_connection, query)
        rows = _normalize_query_result(result)
        values: List[Any] = []
        for row in rows:
            if isinstance(row, dict) and field_name in row:
                values.append(row[field_name])
        return values

    def distinct_values_sync(self, field: str) -> List[Any]:
        """Return a flat list of distinct values for ``field`` synchronously."""
        field_name = field.name if hasattr(field, "name") else str(field).strip()
        qs = self.distinct(field_name)
        query = qs._build_query()
        exec_connection = qs._get_execution_connection(self.document_class)
        result = qs._exec_query_sync(exec_connection, query)
        rows = _normalize_query_result(result)
        values: List[Any] = []
        for row in rows:
            if isinstance(row, dict) and field_name in row:
                values.append(row[field_name])
        return values

    def count(self) -> Union[int, Any]:  # type: ignore[override]
        """Count documents matching the query.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Returns:
            Number of matching documents (or awaiting resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.count_sync()

        return self._count_async()

    @staticmethod
    def _extract_count_value(result: Any) -> int:
        """Extract integer value from `SELECT count()` responses."""
        if not result:
            return 0

        rows = _normalize_query_result(result)
        if not rows:
            return 0

        if isinstance(rows, list) and rows:
            first = rows[0]
            if isinstance(first, dict):
                # Prefer explicit count key when present
                if "count" in first:
                    try:
                        return int(first["count"])
                    except Exception:
                        pass
                # Fallback: first numeric value in row
                for value in first.values():
                    if isinstance(value, (int, float)):
                        return int(value)

        return 0

    async def _count_async(self) -> int:
        """Internal async implementation of count()."""
        collection_name = self.document_class._get_collection_name()
        count_query = f"SELECT count() FROM {escape_identifier(str(collection_name))}"

        version_clause = self._build_version_clause()
        if version_clause:
            count_query += f" {version_clause}"

        if self.query_parts:
            conditions = self._build_conditions()
            count_query += f" WHERE {' AND '.join(conditions)}"

        exec_connection = self._get_execution_connection(self.document_class)
        result = await self._exec_query_async(exec_connection, count_query)

        return self._extract_count_value(result)

    def count_sync(self) -> int:
        """Count documents matching the query synchronously.

        This method builds and executes a count query to count the number
        of documents matching the query.

        Returns:
            Number of matching documents
        """
        collection_name = self.document_class._get_collection_name()
        count_query = f"SELECT count() FROM {escape_identifier(str(collection_name))}"

        version_clause = self._build_version_clause()
        if version_clause:
            count_query += f" {version_clause}"

        if self.query_parts:
            conditions = self._build_conditions()
            count_query += f" WHERE {' AND '.join(conditions)}"

        exec_connection = self._get_execution_connection(self.document_class)
        result = self._exec_query_sync(exec_connection, count_query)

        return self._extract_count_value(result)

    def exists(self, **kwargs: Any) -> Union[bool, Any]:
        """Check whether at least one document matches the query (polyglot sync/async)."""
        if not self.connection.is_async():
            return self.exists_sync(**kwargs)
        return self._exists_async(**kwargs)

    async def _exists_async(self, **kwargs: Any) -> bool:
        qs = self.filter(**kwargs) if kwargs else self._clone()
        qs.limit_value = 1
        qs.select_fields = ["id"]
        query = qs._build_query()
        exec_connection = qs._get_execution_connection(self.document_class)
        result = await qs._exec_query_async(exec_connection, query)
        return bool(_normalize_query_result(result))

    def exists_sync(self, **kwargs: Any) -> bool:
        """Check whether at least one document matches the query synchronously."""
        qs = self.filter(**kwargs) if kwargs else self._clone()
        qs.limit_value = 1
        qs.select_fields = ["id"]
        query = qs._build_query()
        exec_connection = qs._get_execution_connection(self.document_class)
        result = qs._exec_query_sync(exec_connection, query)
        return bool(_normalize_query_result(result))

    def edge_exists(
        self,
        source: Any = None,
        target: Any = None,
        **filters: Any,
    ) -> Union[bool, Any]:
        """Check whether at least one relation/edge exists between *source* (``in``) and *target* (``out``)."""
        qs = self.where_edge(source=source, target=target, **filters)
        return qs.exists()

    def edge_exists_sync(
        self,
        source: Any = None,
        target: Any = None,
        **filters: Any,
    ) -> bool:
        """Check synchronously whether at least one relation/edge exists between *source* and *target*."""
        qs = self.where_edge(source=source, target=target, **filters)
        return qs.exists_sync()

    def get_edge(
        self,
        source: Any = None,
        target: Any = None,
        **filters: Any,
    ) -> Union[Any, Any]:
        """Fetch the first relation/edge matching *source* (``in``), *target* (``out``), and *filters*."""
        qs = self.where_edge(source=source, target=target, **filters)
        return qs.first()

    def get_edge_sync(
        self,
        source: Any = None,
        target: Any = None,
        **filters: Any,
    ) -> Any:
        """Synchronously fetch the first relation/edge matching *source*, *target*, and *filters*."""
        qs = self.where_edge(source=source, target=target, **filters)
        return qs.first_sync()

    def _prepare_partial_update_payload(
        self,
        record_id: Any,
        values: Any = None,
        *,
        mode: str = "set",
        returning: Optional[str] = "after",
        **kwargs: Any,
    ) -> Tuple[str, Dict[str, Any]]:
        """Build a parameterized partial-update statement and bound variables."""
        from ..document import serialize_http_safe
        from ..expr import Expr
        from ..surrealql import build_partial_update_statement

        collection = (
            self.document_class._get_collection_name()
            if self.document_class is not None
            else None
        )
        normalized_mode = (mode or "set").strip().lower()
        if "set_fields" in kwargs:
            values = kwargs.pop("set_fields")
            normalized_mode = "set"
        elif "merge_fields" in kwargs:
            values = kwargs.pop("merge_fields")
            normalized_mode = "merge"
        elif "content" in kwargs:
            values = kwargs.pop("content")
            normalized_mode = "content"
        elif "patch" in kwargs:
            values = kwargs.pop("patch")
            normalized_mode = "patch"
        if "mode" in kwargs:
            normalized_mode = kwargs.pop("mode").strip().lower()

        if normalized_mode == "patch":
            if values is None:
                raise ValueError("partial_update(mode='patch') requires patch operations in 'values'")
            safe_ops = serialize_http_safe(list(values))
            return build_partial_update_statement(
                record_id,
                safe_ops,
                table=collection,
                mode="patch",
                returning=returning,
            )

        merged: Dict[str, Any] = {}
        if isinstance(values, dict):
            merged.update(values)
        elif values is not None:
            raise ValueError("values must be a dict for mode='set', 'merge', or 'content'")
        if kwargs:
            merged.update(kwargs)

        converted: Dict[str, Any] = {}
        fields_map = getattr(self.document_class, "_fields", {}) or {}
        for k, v in merged.items():
            field_obj = fields_map.get(k)
            if field_obj is None:
                for f_obj in fields_map.values():
                    if getattr(f_obj, "db_field", None) == k:
                        field_obj = f_obj
                        break
            db_key = (
                str(field_obj.db_field)
                if field_obj is not None and getattr(field_obj, "db_field", None)
                else str(k)
            )
            if isinstance(v, Expr):
                converted[db_key] = v
            else:
                db_val = v
                if field_obj is not None and hasattr(field_obj, "to_db"):
                    try:
                        db_val = field_obj.to_db(v)
                    except Exception:
                        db_val = v
                converted[db_key] = serialize_http_safe(db_val)

        return build_partial_update_statement(
            record_id,
            converted,
            table=collection,
            mode=normalized_mode,
            returning=returning,
        )

    def _hydrate_action_result(
        self,
        raw_result: Any,
        returning: Optional[str] = "after",
        hydrate: bool = True,
    ) -> Any:
        """Normalize and optionally hydrate the result of a partial update or action template."""
        if returning is not None and str(returning).strip().lower() == "none":
            return None
        rows = _normalize_query_result(raw_result)
        if not rows:
            return None
        if not hydrate or (returning is not None and str(returning).strip().lower() == "diff"):
            return rows[0] if len(rows) == 1 else rows
        hydrated = [
            self.document_class.from_db(row)
            if isinstance(row, dict) and self.document_class is not None
            else row
            for row in rows
        ]
        return hydrated[0] if len(hydrated) == 1 else hydrated

    def partial_update(
        self,
        record_id: Any,
        values: Any = None,
        *,
        mode: str = "set",
        returning: Optional[str] = "after",
        hydrate: bool = True,
        **kwargs: Any,
    ) -> Union[Any, Any]:
        """Apply a partial update (SET / MERGE / CONTENT / PATCH) to a bound record ID (polyglot)."""
        if not self.connection.is_async():
            return self.partial_update_sync(
                record_id,
                values,
                mode=mode,
                returning=returning,
                hydrate=hydrate,
                **kwargs,
            )
        return self._partial_update_async(
            record_id,
            values,
            mode=mode,
            returning=returning,
            hydrate=hydrate,
            **kwargs,
        )

    async def _partial_update_async(
        self,
        record_id: Any,
        values: Any = None,
        *,
        mode: str = "set",
        returning: Optional[str] = "after",
        hydrate: bool = True,
        **kwargs: Any,
    ) -> Any:
        sql, params = self._prepare_partial_update_payload(
            record_id, values, mode=mode, returning=returning, **kwargs
        )
        raw = await self.connection.client.query(sql, params)
        return self._hydrate_action_result(raw, returning=returning, hydrate=hydrate)

    def partial_update_sync(
        self,
        record_id: Any,
        values: Any = None,
        *,
        mode: str = "set",
        returning: Optional[str] = "after",
        hydrate: bool = True,
        **kwargs: Any,
    ) -> Any:
        """Apply a partial update (SET / MERGE / CONTENT / PATCH) to a bound record ID synchronously."""
        sql, params = self._prepare_partial_update_payload(
            record_id, values, mode=mode, returning=returning, **kwargs
        )
        raw = self.connection.client.query(sql, params)
        return self._hydrate_action_result(raw, returning=returning, hydrate=hydrate)

    def get(
        self, dereference: bool = False, allow_none: bool = False, **kwargs: Any
    ) -> Union[Any, Any]:
        """Get a single document matching the query.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Args:
            dereference: Whether to dereference references (default: False)
            allow_none: If True, return None instead of raising DoesNotExist (default: False)
            **kwargs: Field names and values to filter by

        Returns:
            The matching document, or None if allow_none is True (or awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.get_sync(
                dereference=dereference, allow_none=allow_none, **kwargs
            )

        return self._get_async(dereference=dereference, allow_none=allow_none, **kwargs)

    async def _get_async(
        self, dereference: bool = False, allow_none: bool = False, **kwargs: Any
    ) -> Any:
        """Internal async implementation of get()."""
        queryset = self.filter(**kwargs)
        queryset.limit_value = 2  # Get 2 to check for multiple
        results = await queryset.all(dereference=dereference)

        if not results:
            if allow_none:
                return None
            raise DoesNotExist(
                f"{self.document_class.__name__} matching query does not exist."
            )
        if len(results) > 1:
            raise MultipleObjectsReturned(
                f"Multiple {self.document_class.__name__} objects returned instead of one"
            )

        return results[0]

    def get_sync(
        self, dereference: bool = False, allow_none: bool = False, **kwargs: Any
    ) -> Any:
        """Get a single document matching the query synchronously.

        This method applies filters and ensures that exactly one document is returned.

        Args:
            dereference: Whether to dereference references (default: False)
            allow_none: If True, return None instead of raising DoesNotExist (default: False)
            **kwargs: Field names and values to filter by

        Returns:
            The matching document, or None if allow_none is True and it doesn't exist.

        Raises:
            DoesNotExist: If no matching document is found and allow_none is False
            MultipleObjectsReturned: If multiple matching documents are found
        """
        queryset = self.filter(**kwargs)
        queryset.limit_value = 2  # Get 2 to check for multiple
        results = queryset.all_sync(dereference=dereference)

        if not results:
            if allow_none:
                return None
            raise DoesNotExist(
                f"{self.document_class.__name__} matching query does not exist."
            )
        if len(results) > 1:
            raise MultipleObjectsReturned(
                f"Multiple {self.document_class.__name__} objects returned instead of one"
            )

        return results[0]

    def create(self, **kwargs: Any) -> Union[Any, Any]:
        """Create a new document.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Args:
            **kwargs: Field names and values for the new document

        Returns:
            The created document (or awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.create_sync(**kwargs)

        return self._create_async(**kwargs)

    async def _create_async(self, **kwargs: Any) -> Any:
        """Internal async implementation of create()."""
        document = self.document_class(**kwargs)
        return await document.save(self.connection)

    def create_sync(self, **kwargs: Any) -> Any:
        """Create a new document synchronously.

        This method creates a new document with the given field values.

        Args:
            **kwargs: Field names and values for the new document

        Returns:
            The created document
        """
        document = self.document_class(**kwargs)
        return document.save_sync(self.connection)

    def update(
        self, returning: Optional[str] = None, **kwargs: Any
    ) -> Union[List[Any], Any]:
        """Update documents matching the query.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Args:
            returning: Return policy ('before', 'after', 'diff', or None)
            **kwargs: Field names and values to update

        Returns:
            List of updated documents (or awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.update_sync(returning=returning, **kwargs)

        return self._update_async(returning=returning, **kwargs)

    async def _update_async(
        self, returning: Optional[str] = None, **kwargs: Any
    ) -> List[Any]:
        """Internal async implementation of update()."""
        # PERFORMANCE OPTIMIZATION: Use direct record access for bulk operations
        if self._bulk_id_selection:
            # Direct UPDATE table:id1, table:id2, ... SET ... eliminates subquery overhead
            record_ids = [
                self._format_record_id(id_val) for id_val in self._bulk_id_selection
            ]
            update_query = (
                f"UPDATE {', '.join(escape_record_id_str(str(r)) for r in record_ids)}"
                f" SET {', '.join(f'{k} = {escape_literal(v)}' for k, v in kwargs.items())}"
            )
            if returning in ("before", "after", "diff"):
                update_query += f" RETURN {returning.upper()}"

            result = await self._exec_query_async(update_query)
            rows = _normalize_query_result(result)
            if not rows:
                return []
            return [self.document_class.from_db(doc) for doc in rows]
        elif self._id_range_selection:
            # For range operations, use subquery with direct record access
            optimized_query = self._build_direct_record_query()
            if optimized_query:
                subquery = optimized_query.replace("SELECT *", "SELECT id")
                update_query = f"UPDATE ({subquery}) SET {', '.join(f'{k} = {escape_literal(v)}' for k, v in kwargs.items())}"
                if returning in ("before", "after", "diff"):
                    update_query += f" RETURN {returning.upper()}"

                result = await self._exec_query_async(update_query)

                rows = _normalize_query_result(result)
                if not rows:
                    return []
                return [self.document_class.from_db(doc) for doc in rows]

        # Fall back to regular update query
        collection = self.document_class._get_collection_name()
        update_query = f"UPDATE {escape_identifier(str(collection))}"

        update_query += (
            f" SET {', '.join(f'{k} = {escape_literal(v)}' for k, v in kwargs.items())}"
        )

        if self.query_parts:
            conditions = self._build_conditions()
            update_query += f" WHERE {' AND '.join(conditions)}"

        if returning in ("before", "after", "diff"):
            update_query += f" RETURN {returning.upper()}"

        result = await self._exec_query_async(update_query)

        rows = _normalize_query_result(result)
        if not rows:
            return []

        return [self.document_class.from_db(doc) for doc in rows]

    def update_sync(self, returning: Optional[str] = None, **kwargs: Any) -> List[Any]:
        """Update documents matching the query synchronously with performance optimizations.

        This method updates documents matching the query with the given field values.
        Uses direct record access for bulk ID operations for better performance.

        Args:
            **kwargs: Field names and values to update

        Returns:
            List of updated documents
        """
        # PERFORMANCE OPTIMIZATION: Use direct record access for bulk operations
        if self._bulk_id_selection:
            # Direct UPDATE table:id1, table:id2, ... SET ... eliminates subquery overhead
            record_ids = [
                self._format_record_id(id_val) for id_val in self._bulk_id_selection
            ]
            update_query = (
                f"UPDATE {', '.join(escape_record_id_str(str(r)) for r in record_ids)}"
                f" SET {', '.join(f'{k} = {escape_literal(v)}' for k, v in kwargs.items())}"
            )
            if returning in ("before", "after", "diff"):
                update_query += f" RETURN {returning.upper()}"

            result = self._exec_query_sync(update_query)
            rows = _normalize_query_result(result)
            if not rows:
                return []
            return [self.document_class.from_db(doc) for doc in rows]
        elif self._id_range_selection:
            # For range operations, use subquery with direct record access
            optimized_query = self._build_direct_record_query()
            if optimized_query:
                subquery = optimized_query.replace("SELECT *", "SELECT id")
                update_query = f"UPDATE ({subquery}) SET {', '.join(f'{k} = {escape_literal(v)}' for k, v in kwargs.items())}"
                if returning in ("before", "after", "diff"):
                    update_query += f" RETURN {returning.upper()}"

                result = self._exec_query_sync(update_query)

                rows = _normalize_query_result(result)
                if not rows:
                    return []
                return [self.document_class.from_db(doc) for doc in rows]

        # Fall back to regular update query
        collection = self.document_class._get_collection_name()
        update_query = f"UPDATE {escape_identifier(str(collection))}"

        update_query += (
            f" SET {', '.join(f'{k} = {escape_literal(v)}' for k, v in kwargs.items())}"
        )

        if self.query_parts:
            conditions = self._build_conditions()
            update_query += f" WHERE {' AND '.join(conditions)}"

        if returning in ("before", "after", "diff"):
            update_query += f" RETURN {returning.upper()}"

        result = self._exec_query_sync(update_query)

        rows = _normalize_query_result(result)
        if not rows:
            return []

        return [self.document_class.from_db(doc) for doc in rows]

    def delete(self) -> Union[int, Any]:
        """Delete documents matching the query.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Returns:
            Number of deleted documents (or awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.delete_sync()

        return self._delete_async()

    def _build_delete_query(self) -> str:
        """Build a DELETE statement that returns the rows it removed.

        ``RETURN BEFORE`` is mandatory for an accurate count: without it
        SurrealDB returns an empty result set, so every delete would report 0.
        It also makes the count truthful for bulk ID deletes, where some of the
        requested IDs may not exist.
        """
        if self._bulk_id_selection:
            # Direct record deletion: DELETE table:id1, table:id2, ...
            record_ids = [
                self._format_record_id(id_val) for id_val in self._bulk_id_selection
            ]
            query = f"DELETE {', '.join(escape_record_id_str(str(r)) for r in record_ids)}"
        elif self._id_range_selection and (
            optimized_query := self._build_direct_record_query()
        ):
            # Range operations: use a subquery over direct record access
            subquery = optimized_query.replace("SELECT *", "SELECT id")
            query = f"DELETE ({subquery})"
        else:
            query = f"DELETE FROM {escape_identifier(str(self.document_class._get_collection_name()))}"
            if self.query_parts:
                conditions = self._build_conditions()
                query += f" WHERE {' AND '.join(conditions)}"

        return f"{query} RETURN BEFORE"

    async def _delete_async(self) -> int:
        """Internal async implementation of delete()."""
        result = await self._exec_query_async(self._build_delete_query())
        return len(_normalize_query_result(result))

    def delete_sync(self) -> int:
        """Delete documents matching the query synchronously.

        Uses direct record access for bulk ID and range operations.

        Returns:
            Number of deleted documents
        """
        result = self._exec_query_sync(self._build_delete_query())
        return len(_normalize_query_result(result))

    def bulk_create(
        self,
        documents: List[Any],
        batch_size: int = 1000,
        validate: bool = True,
        return_documents: bool = True,
    ) -> Union[List[Any], int, Any]:
        """Create multiple documents in a single operation.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Args:
            documents: List of Document instances to create
            batch_size: Number of documents per batch (default: 1000)
            validate: Whether to validate documents (default: True)
            return_documents: Whether to return created documents (default: True)

        Returns:
            List of created documents or count (or awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.bulk_create_sync(
                documents, batch_size, validate, return_documents
            )

        return self._bulk_create_async(
            documents, batch_size, validate, return_documents
        )

    async def _bulk_create_async(
        self,
        documents: List[Any],
        batch_size: int = 1000,
        validate: bool = True,
        return_documents: bool = True,
    ) -> Union[List[Any], int]:
        """Internal async implementation of bulk_create()."""
        if not documents:
            return [] if return_documents else 0

        collection = self.document_class._get_collection_name()
        total_created = 0
        created_docs = [] if return_documents else None

        # Process in batches
        for i in range(0, len(documents), batch_size):
            batch = documents[i : i + batch_size]

            # Validate batch if required
            if validate:
                # Sequential validation since validate() is synchronous
                for doc in batch:
                    doc.validate()

            # Send all documents in a single INSERT batch.
            # SurrealDB INSERT INTO ... $_data accepts "id" fields in the data,
            # so documents with explicit IDs are created at those IDs without
            # requiring individual upsert round-trips.
            data = [doc.to_db() for doc in batch]

            try:
                result = await self.connection.client.insert(collection, data)

                if return_documents and result:
                    batch_docs = [
                        self.document_class.from_db(doc_data) for doc_data in result
                    ]
                    created_docs.extend(batch_docs)
                    total_created += len(batch_docs)
                elif result:
                    total_created += len(result)
            except Exception as e:
                logger.error(f"Error in bulk create batch: {str(e)}")

        return created_docs if return_documents else total_created

    def upsert(self, **kwargs) -> Union["Document", Any]:
        """Upsert a document: update if exists, otherwise create.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Args:
            **kwargs: The data to upsert

        Returns:
            The upserted document (or awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.upsert_sync(**kwargs)

        return self._upsert_async(**kwargs)

    async def _upsert_async(self, **kwargs) -> "Document":
        """Internal async implementation of upsert()."""
        collection = self.document_class._get_collection_name()

        # We need an ID to perform upsert, either from kwargs or a direct ID filter
        doc_id = kwargs.get("id")
        if not doc_id:
            # Check if an ID filter exists
            for field, op, value in self.query_parts:
                if field == "id" and op == "=":
                    doc_id = value
                    break

        if not doc_id:
            from .exceptions import ValueError

            raise ValueError(
                "upsert() requires an 'id' either in kwargs or as an exact filter"
            )

        # Ensure ID format is <collection>:<id>
        if isinstance(doc_id, str) and ":" not in doc_id:
            record_id_str = f"{collection}:{doc_id}"
        else:
            record_id_str = str(doc_id)

        # Remove ID from kwargs since it goes in the URL path for SurrealDB
        data = {k: v for k, v in kwargs.items() if k != "id"}

        # Serialize data
        from ..document import serialize_http_safe

        data = serialize_http_safe(data)

        # Upsert in SurrealDB merges if exists, creates if not
        # Since client.upsert uses RecordID object, we convert
        from surrealdb import RecordID

        from ..utils.parsing import strip_record_id_brackets

        id_part = strip_record_id_brackets(
            record_id_str.partition(":")[2] if ":" in record_id_str else record_id_str
        )
        id_val = int(id_part) if id_part.isdigit() else id_part
        record = RecordID(collection, id_val)

        result = await self.connection.client.upsert(record, data)

        if not result:
            from .exceptions import DoesNotExist

            raise DoesNotExist(f"Failed to upsert document {record_id_str}")

        # Result might be a list
        doc_data = result[0] if isinstance(result, list) else result
        return self.document_class.from_db(doc_data)

    def upsert_sync(self, **kwargs) -> "Document":
        """Upsert a document synchronously: update if exists, otherwise create.

        Args:
            **kwargs: The data to upsert

        Returns:
            The upserted document
        """
        collection = self.document_class._get_collection_name()

        # We need an ID to perform upsert, either from kwargs or a direct ID filter
        doc_id = kwargs.get("id")
        if not doc_id:
            # Check if an ID filter exists
            for field, op, value in self.query_parts:
                if field == "id" and op == "=":
                    doc_id = value
                    break

        if not doc_id:
            raise ValueError(
                "upsert() requires an 'id' either in kwargs or as an exact filter"
            )

        # Ensure ID format is <collection>:<id>
        if isinstance(doc_id, str) and ":" not in doc_id:
            record_id_str = f"{collection}:{doc_id}"
        else:
            record_id_str = str(doc_id)

        # Remove ID from kwargs
        data = {k: v for k, v in kwargs.items() if k != "id"}

        from ..document import serialize_db_safe

        data = serialize_db_safe(data)

        # Use UPSERT syntax in a query directly since sync SDK doesn't expose upsert reliably
        query = f"UPSERT {escape_record_id_str(str(record_id_str))} CONTENT $data"

        result = self.connection.client.query(query, {"data": data})

        if not result or not result[0]:
            from ..exceptions import DoesNotExist

            raise DoesNotExist(f"Failed to upsert document {record_id_str}")

        row = result[0]
        doc_data = row[0] if isinstance(row, list) else row
        return self.document_class.from_db(doc_data)

    def bulk_create_sync(
        self,
        documents: List[Any],
        batch_size: int = 1000,
        validate: bool = True,
        return_documents: bool = True,
    ) -> Union[List[Any], int]:
        """Create multiple documents in a single operation synchronously.

        This method creates multiple documents in a single operation, processing
        them in batches for better performance. It can optionally validate the
        documents and return the created documents.

        Args:
            documents: List of Document instances to create
            batch_size: Number of documents per batch (default: 1000)
            validate: Whether to validate documents (default: True)
            return_documents: Whether to return created documents (default: True)

        Returns:
            List of created documents with their IDs set if return_documents=True,
            otherwise returns the count of created documents
        """
        if not documents:
            return [] if return_documents else 0

        collection = self.document_class._get_collection_name()
        total_created = 0
        created_docs = [] if return_documents else None

        # Process in batches
        for i in range(0, len(documents), batch_size):
            batch = documents[i : i + batch_size]

            # Validate batch if required
            if validate:
                # Sequential validation for sync version
                for doc in batch:
                    doc.validate()

            # Convert batch to DB representation
            data = [doc.to_db() for doc in batch]
            from ..document import serialize_db_safe

            data = [serialize_db_safe(d) for d in data]

            # Construct optimized bulk insert query
            query = f"INSERT INTO {escape_identifier(str(collection))} $batch;"

            # Execute batch insert
            try:
                raw = self.connection.client.query(query, {"batch": data})

                rows = _normalize_query_result(raw)

                if return_documents and rows:
                    batch_docs = [
                        self.document_class.from_db(doc_data) for doc_data in rows
                    ]
                    created_docs.extend(batch_docs)
                    total_created += len(batch_docs)
                elif rows:
                    total_created += len(rows)

            except Exception as e:
                # Log error and continue with next batch
                logger.error(f"Error in bulk create batch: {str(e)}")
                continue

        return created_docs if return_documents else total_created

    def explain(self, full: bool = False) -> Union[List[Dict[str, Any]], Any]:
        """Get query execution plan for performance analysis.

        Polyglot method: executes synchronously if the connection is synchronous,
        otherwise returns an awaitable.

        Args:
            full: Whether to include full explanation including execution trace (default: False)

        Returns:
            List of execution plan steps (or awaitable resolving to it)
        """
        # If connection is sync, execute sync logic immediately
        if not self.connection.is_async():
            return self.explain_sync(full=full)

        return self._explain_async(full=full)

    async def _explain_async(self, full: bool = False) -> List[Dict[str, Any]]:
        """Internal async implementation of explain()."""
        # If with_explain() was called, explain_value might be set.
        # But we override duplicates anyway.
        query = self._build_query()
        if "EXPLAIN" not in query:
            query += " EXPLAIN FULL" if full else " EXPLAIN"
        elif full and "EXPLAIN FULL" not in query:
            query = query.replace("EXPLAIN", "EXPLAIN FULL")

        result = await self._exec_query_async(query)
        return result[0] if result and result[0] else []

    def explain_sync(self, full: bool = False) -> List[Dict[str, Any]]:
        """Get query execution plan for performance analysis synchronously.

        Args:
            full: Whether to include full explanation including execution trace (default: False)

        Returns:
            List of execution plan steps with details
        """
        query = self._build_query()
        if "EXPLAIN" not in query:
            query += " EXPLAIN FULL" if full else " EXPLAIN"
        elif full and "EXPLAIN FULL" not in query:
            query = query.replace("EXPLAIN", "EXPLAIN FULL")

        result = self._exec_query_sync(query)
        return result[0] if result and result[0] else []

    def suggest_indexes(self) -> List[str]:
        """Suggest indexes based on current query patterns.

        Analyzes the current query conditions and suggests optimal
        indexes that could improve performance.

        Returns:
            List of suggested DEFINE INDEX statements

        Example::

            suggestions = User.objects.filter(age__lt=18, city="NYC").suggest_indexes()
            for suggestion in suggestions:
                print(f"Consider: {suggestion}")
        """
        suggestions = []
        collection_name = self.document_class._get_collection_name()

        # Analyze filter conditions
        analyzed_fields = set()
        for field, op, value in self.query_parts:
            if (
                field != "id" and field not in analyzed_fields
            ):  # ID doesn't need indexing
                analyzed_fields.add(field)
                if op in ("=", "!=", ">", "<", ">=", "<=", "IN", "NOT IN"):
                    suggestions.append(
                        f"DEFINE INDEX idx_{collection_name}_{field} ON {collection_name} FIELDS {field}"
                    )

        # Suggest compound indexes for multiple conditions
        if len(analyzed_fields) > 1:
            field_list = ", ".join(sorted(analyzed_fields))
            suggestions.append(
                f"DEFINE INDEX idx_{collection_name}_compound ON {collection_name} FIELDS {field_list}"
            )

        # Suggest order by indexes
        if self.order_by_value:
            order_field, _ = self.order_by_value
            if order_field not in analyzed_fields:
                suggestions.append(
                    f"DEFINE INDEX idx_{collection_name}_{order_field} ON {collection_name} FIELDS {order_field}"
                )

        return list(set(suggestions))  # Remove duplicates

    async def reactive(self) -> "ReactiveQuerySet":
        """
        Return a ReactiveQuerySet that stays in sync with the database.

        This method initializes a ReactiveQuerySet, which performs an initial fetch
        and then subscribes to live updates to keep the local list current.

        Returns:
            A new ReactiveQuerySet instance.
        """
        from ..reactive import ReactiveQuerySet

        rqs = ReactiveQuerySet(self)
        await rqs.sync()
        return rqs
