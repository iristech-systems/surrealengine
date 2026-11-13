"""Connection management for SurrealDB with pooling and registry support.

This module provides connection classes for both synchronous and asynchronous
operations with SurrealDB. It includes connection pooling, retry logic,
and a global connection registry for managing multiple database connections.

Classes:
    ConnectionPoolBase: Abstract base class for connection pools
    AsyncConnectionPool: Asynchronous connection pool implementation
    SyncConnectionPool: Synchronous connection pool implementation
    BaseSurrealEngineConnection: Base connection interface
    SurrealEngineAsyncConnection: Asynchronous connection manager
    SurrealEngineSyncConnection: Synchronous connection manager
    ConnectionRegistry: Global registry for managing connections
"""

import surrealdb
try:
    from surrealdb.errors import ConnectionUnavailableError
except ImportError:
    ConnectionUnavailableError = None
try:
    from surrealdb.errors import TransportError
except ImportError:
    TransportError = None
try:
    from surrealdb.errors import ServerError
except ImportError:
    ServerError = None
try:
    from surrealdb.errors import NotAllowedError
except ImportError:
    NotAllowedError = None
try:
    from surrealdb.errors import HttpStatusError
except ImportError:
    HttpStatusError = None
try:
    from surrealdb.errors import UnsupportedFeatureError
except ImportError:
    UnsupportedFeatureError = None

import time
import logging
import inspect
import re
import datetime
import urllib.parse
from typing import (
    Dict,
    Optional,
    Any,
    Type,
    Union,
    Protocol,
    runtime_checkable,
    List,
    Tuple,
    Callable,
)
from abc import ABC, abstractmethod
from queue import Queue, Empty
from threading import Lock, Event
import asyncio
from contextvars import ContextVar
from .schemaless import SurrealEngine
from contextlib import contextmanager

# Set up logging
logger = logging.getLogger(__name__)

_EMBEDDED_SCHEMES = ("mem://", "memory://", "file://", "surrealkv://", "surrealkv+versioned://")
_EMBEDDED_UNSUPPORTED_SDK_METHODS = {
    "new_session",
    "new_transaction",
    "begin_transaction",
    "sessions",
    "attach",
    "detach",
    "begin",
    "commit",
    "cancel",
    "live",
    "live_of",
    "kill",
    "subscribe_live",
    "export",
    "export_to",
    "import_",
    "health",
}
_TABLE_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _is_embedded_url(url: Optional[str]) -> bool:
    if not url:
        return False
    lowered = str(url).lower()
    return lowered.startswith(_EMBEDDED_SCHEMES)


def _raise_embedded_unsupported(method_name: str, url: Optional[str]) -> None:
    embedded = ", ".join(_EMBEDDED_SCHEMES)
    if UnsupportedFeatureError is not None:
        raise UnsupportedFeatureError(
            f"`{method_name}()` is not supported on embedded connections "
            f"({embedded}). Current URL: {url!r}."
        )
    raise NotImplementedError(
        f"`{method_name}()` is not supported on embedded connections "
        f"({embedded}). Current URL: {url!r}."
    )


def _format_changefeed_since_value(since: Any) -> str:
    """Format SHOW CHANGES `SINCE` value."""
    from .surrealql import escape_literal

    if isinstance(since, int):
        return str(since)
    if isinstance(since, datetime.datetime):
        return escape_literal(since)
    if isinstance(since, str):
        stripped = since.strip()
        if stripped.isdigit():
            return stripped
        if stripped.startswith("d'") and stripped.endswith("'"):
            return stripped
        # Treat as ISO-like string datetime
        try:
            return escape_literal(
                datetime.datetime.fromisoformat(stripped.replace("Z", "+00:00"))
            )
        except ValueError:
            raise ValueError(
                "Invalid `since` value. Use versionstamp int, ISO datetime string, "
                "or SurrealQL datetime literal like d'2026-04-03T00:00:00Z'."
            )

    return escape_literal(since)


def _validate_changefeed_table_name(table: str) -> str:
    """Validate table name for SHOW CHANGES query construction."""
    if not isinstance(table, str):
        raise TypeError("table must be a string")
    stripped = table.strip()
    if not stripped:
        raise ValueError("table must be a non-empty SurrealDB table name")
    if not _TABLE_NAME_PATTERN.match(stripped):
        raise ValueError(
            "Invalid table name for SHOW CHANGES. "
            "Allowed format: ^[A-Za-z_][A-Za-z0-9_]*$."
        )
    return stripped


# Optional OpenTelemetry
try:
    from opentelemetry import trace as _otel_trace  # type: ignore

    _otel_tracer = _otel_trace.get_tracer("surrealengine.connection")
except Exception:
    _otel_trace = None
    _otel_tracer = None


@contextmanager
def _maybe_span(name: str, attributes: Optional[Dict[str, Any]] = None):
    if _otel_tracer is None:
        yield None
        return
    span = _otel_tracer.start_span(name)
    if attributes:
        for k, v in attributes.items():
            try:
                span.set_attribute(k, v)
            except Exception:
                pass
    try:
        yield span
    finally:
        try:
            span.end()
        except Exception:
            pass


# ContextVar-backed default connection (per-task)
_default_connection_var: ContextVar[
    Optional[Union["SurrealEngineAsyncConnection", "SurrealEngineSyncConnection"]]
] = ContextVar("surrealengine_default_connection", default=None)

# ContextVar for transaction connection pinning (per-task)
_current_transaction_connection: ContextVar[Optional[Any]] = ContextVar(
    "surrealengine_transaction_connection", default=None
)


def set_default_connection(
    conn: Union["SurrealEngineAsyncConnection", "SurrealEngineSyncConnection"],
) -> None:
    """Set per-task default connection using ContextVar."""
    _default_connection_var.set(conn)


def get_default_connection(
    async_mode: bool = True,
) -> Union["SurrealEngineAsyncConnection", "SurrealEngineSyncConnection"]:
    """Get default connection preferring ContextVar, else global registry.
    Falls back to ConnectionRegistry.get_default_connection to preserve existing behavior.
    """
    conn = _default_connection_var.get()
    if conn is not None:
        if async_mode and type(conn).__name__ == "SurrealEngineAsyncConnection":
            return conn
        if not async_mode and type(conn).__name__ == "SurrealEngineSyncConnection":
            return conn
    # Fallback to global registry
    return ConnectionRegistry.get_default_connection(async_mode=async_mode)


class ConnectionPoolBase(ABC):
    """Base class for connection pools.

    This abstract class defines the common interface and functionality for
    both synchronous and asynchronous connection pools.

    Attributes:
        url: The URL of the SurrealDB server
        namespace: The namespace to use
        database: The database to use
        username: The username for authentication
        password: The password for authentication
        pool_size: Maximum number of connections in the pool
        max_idle_time: Maximum time in seconds a connection can be idle before being closed
        connect_timeout: Timeout in seconds for establishing a connection
        operation_timeout: Timeout in seconds for operations
        retry_limit: Maximum number of retries for failed operations
        retry_delay: Initial delay in seconds between retries
        retry_backoff: Backoff multiplier for retry delay
        validate_on_borrow: Whether to validate connections when borrowing from the pool

    """

    def __init__(
        self,
        url: str,
        namespace: Optional[str] = None,
        database: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        token: Optional[str] = None,
        pool_size: int = 10,
        max_idle_time: int = 60,
        connect_timeout: int = 30,
        operation_timeout: int = 30,
        retry_limit: int = 3,
        retry_delay: float = 1.0,
        retry_backoff: float = 2.0,
        validate_on_borrow: bool = True,
        health_check_interval: int = 30,
        register_unnamed_default: bool = True,
        reconnect: Optional[Any] = None,
        auth: Optional[Any] = None,
        renew_access: Optional[bool] = None,
        streaming: Optional[bool] = None,
        version_check: Optional[bool] = None,
        ping_interval: Optional[float] = None,
        ping_timeout: Optional[float] = None,
        sdk_timeout: Optional[float] = None,
    ) -> None:
        """Initialize a new ConnectionPoolBase.

        Args:
            url: The URL of the SurrealDB server
            namespace: The namespace to use
            database: The database to use
            username: The username for authentication
            password: The password for authentication
            token: The authentication token to use (if provided, overrides username/password)
            pool_size: Maximum number of connections in the pool
            max_idle_time: Maximum time in seconds a connection can be idle before being closed
            connect_timeout: Timeout in seconds for establishing a connection
            operation_timeout: Timeout in seconds for operations
            retry_limit: Maximum number of retries for failed operations
            retry_delay: Initial delay in seconds between retries
            retry_backoff: Backoff multiplier for retry delay
            validate_on_borrow: Whether to validate connections when borrowing from the pool

        """
        self.url = url
        self.namespace = namespace
        self.database = database
        self.username = username
        self.password = password
        self.token = token
        self.pool_size = max(1, pool_size)
        self.max_idle_time = max(0, max_idle_time)
        self.connect_timeout = max(1, connect_timeout)
        self.operation_timeout = max(1, operation_timeout)
        self.retry_limit = max(0, retry_limit)
        self.retry_delay = max(0.1, retry_delay)
        self.retry_backoff = max(1.0, retry_backoff)
        self.validate_on_borrow = validate_on_borrow
        self.health_check_interval = max(0, int(health_check_interval))

        # Initialize pool statistics
        self.created_connections = 0
        self.borrowed_connections = 0
        self.returned_connections = 0
        self.discarded_connections = 0

    @abstractmethod
    def create_connection(self) -> Any:
        """Create a new connection.

        Returns:
            A new connection

        """
        pass

    @abstractmethod
    def validate_connection(self, connection: Any) -> bool:
        """Validate a connection.

        Args:
            connection: The connection to validate

        Returns:
            True if the connection is valid, False otherwise

        """
        pass

    @abstractmethod
    def close_connection(self, connection: Any) -> None:
        """Close a connection.

        Args:
            connection: The connection to close

        """
        pass

    @abstractmethod
    def get_connection(self) -> Any:
        """Get a connection from the pool.

        Returns:
            A connection from the pool

        """
        pass

    @abstractmethod
    def return_connection(self, connection: Any) -> None:
        """Return a connection to the pool.

        Args:
            connection: The connection to return

        """
        pass

    @abstractmethod
    def close(self) -> None:
        """Close the pool and all connections."""
        pass


class SyncConnectionPool(ConnectionPoolBase):
    """Synchronous connection pool for SurrealDB.

    This class manages a pool of synchronous connections to a SurrealDB database.
    It handles connection creation, validation, and reuse, and provides methods
    for acquiring and releasing connections.

    The connections returned by this pool are wrapped in SurrealEngineSyncConnection
    objects, which can be used with the Document class and other SurrealEngine
    functionality that expects a SurrealEngineSyncConnection.

    Attributes:
        pool: Queue of available connections
        in_use: Set of connections currently in use
        lock: Lock for thread-safe operations
        closed: Whether the pool is closed

    """

    def __init__(
        self,
        url: str,
        namespace: Optional[str] = None,
        database: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        token: Optional[str] = None,
        pool_size: int = 10,
        max_idle_time: int = 60,
        connect_timeout: int = 30,
        operation_timeout: int = 30,
        retry_limit: int = 3,
        retry_delay: float = 1.0,
        retry_backoff: float = 2.0,
        validate_on_borrow: bool = True,
        health_check_interval: int = 30,
        register_unnamed_default: bool = True,
        reconnect: Optional[Any] = None,
        auth: Optional[Any] = None,
        renew_access: Optional[bool] = None,
        streaming: Optional[bool] = None,
        version_check: Optional[bool] = None,
        ping_interval: Optional[float] = None,
        ping_timeout: Optional[float] = None,
        sdk_timeout: Optional[float] = None,
    ) -> None:
        """Initialize a new SyncConnectionPool.

        Args:
            url: The URL of the SurrealDB server
            namespace: The namespace to use
            database: The database to use
            username: The username for authentication
            password: The password for authentication
            pool_size: Maximum number of connections in the pool
            max_idle_time: Maximum time in seconds a connection can be idle before being closed
            connect_timeout: Timeout in seconds for establishing a connection
            operation_timeout: Timeout in seconds for operations
            retry_limit: Maximum number of retries for failed operations
            retry_delay: Initial delay in seconds between retries
            retry_backoff: Backoff multiplier for retry delay
            validate_on_borrow: Whether to validate connections when borrowing from the pool

        """
        super().__init__(
            url,
            namespace,
            database,
            username,
            password,
            token,
            pool_size,
            max_idle_time,
            connect_timeout,
            operation_timeout,
            retry_limit,
            retry_delay,
            retry_backoff,
            validate_on_borrow,
            health_check_interval=health_check_interval,
        )

        # Initialize the pool
        self.pool: Queue = Queue(maxsize=self.pool_size)
        self.in_use: Dict[
            "SurrealEngineSyncConnection", float
        ] = {}  # Connection -> timestamp when borrowed
        self._available_last_used: Dict["SurrealEngineSyncConnection", float] = {}
        self.lock = Lock()
        self.closed = False
        # Health check config
        self._stop_event = Event()
        from threading import Thread

        self._health_thread = Thread(target=self._health_check_loop, daemon=True)
        self._health_thread.start()

    def create_connection(self) -> "SurrealEngineSyncConnection":
        """Create a new connection.

        Returns:
            A new connection wrapped in SurrealEngineSyncConnection

        Raises:
            Exception: If the connection cannot be created

        """
        try:
            # Create a SurrealEngineSyncConnection
            connection = SurrealEngineSyncConnection(
                url=self.url,
                namespace=self.namespace,
                database=self.database,
                username=self.username,
                password=self.password,
                token=self.token,
            )

            # Connect to the database
            connection.connect()

            self.created_connections += 1

            return connection
        except Exception as e:
            logger.error(f"Failed to create connection: {str(e)}")
            raise

    def validate_connection(self, connection: "SurrealEngineSyncConnection") -> bool:
        """Validate a connection.

        Args:
            connection: The connection to validate (SurrealEngineSyncConnection)

        Returns:
            True if the connection is valid, False otherwise

        """
        try:
            # Execute a simple query to check if the connection is valid
            if connection.client:
                connection.client.query(
                    "SELECT 1 FROM information_schema.tables LIMIT 1"
                )
                return True
            return False
        except Exception as e:
            logger.warning(f"Connection validation failed: {str(e)}")
            return False

    def close_connection(self, connection: "SurrealEngineSyncConnection") -> None:
        """Close a connection.

        Args:
            connection: The connection to close (SurrealEngineSyncConnection)

        """
        try:
            connection.disconnect()
            self.discarded_connections += 1
        except Exception as e:
            logger.warning(f"Failed to close connection: {str(e)}")

    def get_connection(self) -> "SurrealEngineSyncConnection":
        """Get a connection from the pool.

        Returns:
            A SurrealEngineSyncConnection from the pool

        Raises:
            RuntimeError: If the pool is closed
            Exception: If a connection cannot be obtained

        """
        if self.closed:
            raise RuntimeError("Connection pool is closed")

        # Try to get a connection from the pool
        try:
            connection = self.pool.get(block=False)
            # Update available last used tracking
            self._available_last_used.pop(connection, None)
            # Validate the connection if needed
            if self.validate_on_borrow and not self.validate_connection(connection):
                # Connection is invalid, close it and create a new one
                self.close_connection(connection)
                connection = self.create_connection()
        except Empty:
            # Pool is empty, create a new connection if we haven't reached the limit
            with self.lock:
                if len(self.in_use) < self.pool_size:
                    connection = self.create_connection()
                else:
                    # Wait for a connection to become available
                    try:
                        connection = self.pool.get(timeout=self.connect_timeout)

                        # Validate the connection if needed
                        if self.validate_on_borrow and not self.validate_connection(
                            connection
                        ):
                            # Connection is invalid, close it and create a new one
                            self.close_connection(connection)
                            connection = self.create_connection()
                    except Empty:
                        raise RuntimeError("Timeout waiting for a connection")

        # Mark the connection as in use
        with self.lock:
            self.in_use[connection] = time.time()
            self.borrowed_connections += 1

        return connection

    def return_connection(self, connection: "SurrealEngineSyncConnection") -> None:
        """Return a connection to the pool.

        Args:
            connection: The connection to return (SurrealEngineSyncConnection)

        """
        if self.closed:
            # Pool is closed, just close the connection
            self.close_connection(connection)
            return

        # Remove the connection from the in-use set
        with self.lock:
            if connection in self.in_use:
                del self.in_use[connection]
                self.returned_connections += 1
            else:
                # Connection wasn't borrowed from this pool
                logger.warning(
                    "Attempted to return a connection that wasn't borrowed from this pool"
                )
                return

        # Check if the connection is still valid
        if self.validate_on_borrow and not self.validate_connection(connection):
            # Connection is invalid, close it
            self.close_connection(connection)
            return

        # Return the connection to the pool
        try:
            self.pool.put(connection, block=False)
            self._available_last_used[connection] = time.time()
        except Exception:
            # Pool is full, close the connection
            self.close_connection(connection)

    def close(self) -> None:
        """Close the pool and all connections."""
        if self.closed:
            return

        self.closed = True
        # stop health thread
        self._stop_event.set()

        # Close all connections in the pool
        while not self.pool.empty():
            try:
                connection = self.pool.get(block=False)
                self.close_connection(connection)
            except Empty:
                break

        # Close all in-use connections
        with self.lock:
            for connection in list(self.in_use.keys()):
                self.close_connection(connection)
            self.in_use.clear()

        logger.info(
            f"Connection pool closed. Stats: created={self.created_connections}, "
            f"borrowed={self.borrowed_connections}, returned={self.returned_connections}, "
            f"discarded={self.discarded_connections}"
        )

    def _health_check_loop(self) -> None:
        """Background thread to prune stale available connections and validate pool."""
        while not self._stop_event.wait(self.health_check_interval):
            try:
                self._prune_idle_available()
            except Exception:
                pass

    def _prune_idle_available(self) -> None:
        now = time.time()
        kept: List["SurrealEngineSyncConnection"] = []
        # Drain all available connections non-blocking
        while True:
            try:
                conn = self.pool.get(block=False)
                last = self._available_last_used.pop(conn, now)
                if self.max_idle_time > 0 and (now - last) > self.max_idle_time:
                    # prune
                    self.close_connection(conn)
                else:
                    kept.append(conn)
            except Empty:
                break
        # Requeue kept
        for conn in kept:
            try:
                self.pool.put(conn, block=False)
                self._available_last_used[conn] = now
            except Exception:
                self.close_connection(conn)


class AsyncConnectionPool(ConnectionPoolBase):
    """Asynchronous connection pool for SurrealDB.

    This class manages a pool of asynchronous connections to a SurrealDB database.
    It handles connection creation, validation, and reuse, and provides methods
    for acquiring and releasing connections.

    The connections returned by this pool are wrapped in SurrealEngineAsyncConnection
    objects, which can be used with the Document class and other SurrealEngine
    functionality that expects a SurrealEngineAsyncConnection.

    Attributes:
        pool: List of available connections
        in_use: Dictionary of connections currently in use and their timestamps
        lock: Asyncio lock for thread-safe operations
        closed: Whether the pool is closed

    """

    def __init__(
        self,
        url: str,
        namespace: Optional[str] = None,
        database: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        token: Optional[str] = None,
        pool_size: int = 10,
        max_idle_time: int = 60,
        connect_timeout: int = 30,
        operation_timeout: int = 30,
        retry_limit: int = 3,
        retry_delay: float = 1.0,
        retry_backoff: float = 2.0,
        validate_on_borrow: bool = True,
        health_check_interval: int = 30,
        register_unnamed_default: bool = True,
        reconnect: Optional[Any] = None,
        auth: Optional[Any] = None,
        renew_access: Optional[bool] = None,
        streaming: Optional[bool] = None,
        version_check: Optional[bool] = None,
        ping_interval: Optional[float] = None,
        ping_timeout: Optional[float] = None,
        sdk_timeout: Optional[float] = None,
    ) -> None:
        """Initialize a new AsyncConnectionPool.

        Args:
            url: The URL of the SurrealDB server
            namespace: The namespace to use
            database: The database to use
            username: The username for authentication
            password: The password for authentication
            pool_size: Maximum number of connections in the pool
            max_idle_time: Maximum time in seconds a connection can be idle before being closed
            connect_timeout: Timeout in seconds for establishing a connection
            operation_timeout: Timeout in seconds for operations
            retry_limit: Maximum number of retries for failed operations
            retry_delay: Initial delay in seconds between retries
            retry_backoff: Backoff multiplier for retry delay
            validate_on_borrow: Whether to validate connections when borrowing from the pool

        """
        super().__init__(
            url,
            namespace,
            database,
            username,
            password,
            token,
            pool_size,
            max_idle_time,
            connect_timeout,
            operation_timeout,
            retry_limit,
            retry_delay,
            retry_backoff,
            validate_on_borrow,
            health_check_interval=health_check_interval,
        )

        # Initialize the pool
        self.pool: List["SurrealEngineAsyncConnection"] = []
        self.in_use: Dict[
            "SurrealEngineAsyncConnection", float
        ] = {}  # Connection -> timestamp when borrowed
        self._available_last_used: Dict["SurrealEngineAsyncConnection", float] = {}
        self.lock = asyncio.Lock()
        self.closed = False
        self.connection_waiters: List[asyncio.Future] = []
        # Health checker
        try:
            loop = asyncio.get_running_loop()
            self._health_task = loop.create_task(self._health_check_loop())
        except RuntimeError:
            self._health_task: Optional[asyncio.Task] = None

    async def create_connection(self) -> "SurrealEngineAsyncConnection":
        """Create a new connection.

        Returns:
            A new connection wrapped in SurrealEngineAsyncConnection

        Raises:
            Exception: If the connection cannot be created

        """
        try:
            # Create a SurrealEngineAsyncConnection
            connection = SurrealEngineAsyncConnection(
                url=self.url,
                namespace=self.namespace,
                database=self.database,
                username=self.username,
                password=self.password,
                token=self.token,
            )

            # Connect to the database
            await connection.connect()

            self.created_connections += 1

            return connection
        except Exception as e:
            logger.error(f"Failed to create async connection: {str(e)}")
            raise

    async def validate_connection(
        self, connection: "SurrealEngineAsyncConnection"
    ) -> bool:
        """Validate a connection.

        Args:
            connection: The connection to validate (SurrealEngineAsyncConnection)

        Returns:
            True if the connection is valid, False otherwise

        """
        try:
            # Execute a simple query to check if the connection is valid
            if connection.client:
                await connection.client.query(
                    "SELECT 1 FROM information_schema.tables LIMIT 1"
                )
                return True
            return False
        except Exception as e:
            logger.warning(f"Async connection validation failed: {str(e)}")
            return False

    async def close_connection(
        self, connection: "SurrealEngineAsyncConnection"
    ) -> None:
        """Close a connection.

        Args:
            connection: The connection to close (SurrealEngineAsyncConnection)

        """
        try:
            await connection.disconnect()
            self.discarded_connections += 1
        except Exception as e:
            logger.warning(f"Failed to close async connection: {str(e)}")

    async def get_connection(self) -> "SurrealEngineAsyncConnection":
        """Get a connection from the pool.

        Returns:
            A SurrealEngineAsyncConnection from the pool

        Raises:
            RuntimeError: If the pool is closed
            Exception: If a connection cannot be obtained

        """
        if self.closed:
            raise RuntimeError("Async connection pool is closed")

        async with self.lock:
            # Try to get a connection from the pool
            if self.pool:
                connection = self.pool.pop()
                # Update available last used tracking
                self._available_last_used.pop(connection, None)

                # Validate the connection if needed
                if self.validate_on_borrow:
                    is_valid = await self.validate_connection(connection)
                    if not is_valid:
                        # Connection is invalid, close it and create a new one
                        await self.close_connection(connection)
                        connection = await self.create_connection()
            elif len(self.in_use) < self.pool_size:
                # Pool is empty but we haven't reached the limit, create a new connection
                connection = await self.create_connection()
            else:
                # We've reached the pool size limit, wait for a connection to be returned
                waiter = asyncio.get_running_loop().create_future()
                self.connection_waiters.append(waiter)

                # Release the lock while waiting
                self.lock.release()
                try:
                    # Wait for a connection with timeout
                    connection = await asyncio.wait_for(
                        waiter, timeout=self.connect_timeout
                    )

                    # Validate the connection if needed
                    if self.validate_on_borrow:
                        is_valid = await self.validate_connection(connection)
                        if not is_valid:
                            # Connection is invalid, close it and create a new one
                            await self.close_connection(connection)
                            async with self.lock:
                                connection = await self.create_connection()
                except asyncio.TimeoutError:
                    # Remove the waiter from the list
                    async with self.lock:
                        if waiter in self.connection_waiters:
                            self.connection_waiters.remove(waiter)
                    raise RuntimeError("Timeout waiting for an async connection")
                except Exception:
                    # Remove the waiter from the list
                    async with self.lock:
                        if waiter in self.connection_waiters:
                            self.connection_waiters.remove(waiter)
                    raise
                finally:
                    # Re-acquire the lock
                    await self.lock.acquire()

            # Mark the connection as in use
            self.in_use[connection] = time.time()
            self.borrowed_connections += 1

            return connection

    async def return_connection(
        self, connection: "SurrealEngineAsyncConnection"
    ) -> None:
        """Return a connection to the pool.

        Args:
            connection: The connection to return (SurrealEngineAsyncConnection)

        """
        if self.closed:
            # Pool is closed, just close the connection
            await self.close_connection(connection)
            return

        async with self.lock:
            # Remove the connection from the in-use set
            if connection in self.in_use:
                del self.in_use[connection]
                self.returned_connections += 1
            else:
                # Connection wasn't borrowed from this pool
                logger.warning(
                    "Attempted to return an async connection that wasn't borrowed from this pool"
                )
                return

            # Check if there are waiters
            if self.connection_waiters:
                # Give the connection to the first waiter
                waiter = self.connection_waiters.pop(0)
                if not waiter.done():
                    waiter.set_result(connection)
                    return

            # Check if the connection is still valid
            if self.validate_on_borrow:
                is_valid = await self.validate_connection(connection)
                if not is_valid:
                    # Connection is invalid, close it
                    await self.close_connection(connection)
                    return

            # Return the connection to the pool
            if len(self.pool) < self.pool_size:
                self.pool.append(connection)
                self._available_last_used[connection] = time.time()
            else:
                # Pool is full, close the connection
                await self.close_connection(connection)

    async def close(self) -> None:
        """Close the pool and all connections."""
        if self.closed:
            return

        async with self.lock:
            self.closed = True

            # Cancel background health task
            try:
                if getattr(self, "_health_task", None):
                    self._health_task.cancel()
            except Exception:
                pass

            # Cancel all waiters
            for waiter in self.connection_waiters:
                if not waiter.done():
                    waiter.set_exception(
                        RuntimeError("Async connection pool is closed")
                    )
            self.connection_waiters.clear()

            # Close all connections in the pool
            for connection in self.pool:
                await self.close_connection(connection)
            self.pool.clear()

            # Close all in-use connections
            for connection in list(self.in_use.keys()):
                await self.close_connection(connection)
            self.in_use.clear()

            logger.info(
                f"Async connection pool closed. Stats: created={self.created_connections}, "
                f"borrowed={self.borrowed_connections}, returned={self.returned_connections}, "
                f"discarded={self.discarded_connections}"
            )

    async def _health_check_loop(self) -> None:
        """Background task to prune stale available connections and validate pool."""
        try:
            while not self.closed:
                try:
                    await self._prune_idle_available()
                except Exception:
                    pass
                await asyncio.sleep(self.health_check_interval)
        except asyncio.CancelledError:
            # Task is being cancelled during shutdown
            return

    async def _prune_idle_available(self) -> None:
        now = time.time()
        kept: List["SurrealEngineAsyncConnection"] = []
        # We need to pop all currently available connections and decide whether to keep or close
        async with self.lock:
            # Drain available list into a temp list to examine without holding them in pool
            while self.pool:
                conn = self.pool.pop()
                last = self._available_last_used.pop(conn, now)
                # Decide pruning
                if self.max_idle_time > 0 and (now - last) > self.max_idle_time:
                    # Exceeded idle time; schedule for close outside of lock
                    kept.append((conn, False))  # False -> should close
                else:
                    kept.append((conn, True))  # True -> keep
        # Now process closes and requeue kept without holding the lock
        requeue: List["SurrealEngineAsyncConnection"] = []
        for conn, keep in kept:
            if keep:
                requeue.append(conn)
            else:
                try:
                    await self.close_connection(conn)
                except Exception:
                    pass
        # Requeue kept connections and refresh last used timestamps
        if requeue:
            async with self.lock:
                for conn in requeue:
                    if len(self.pool) < self.pool_size and not self.closed:
                        self.pool.append(conn)
                        self._available_last_used[conn] = now
                    else:
                        try:
                            await self.close_connection(conn)
                        except Exception:
                            pass


class ConnectionEvent:
    """Event types for connection events.

    This class defines the event types that can be emitted by connections.
    """

    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    RECONNECTING = "reconnecting"
    RECONNECTED = "reconnected"
    CONNECTION_FAILED = "connection_failed"
    RECONNECTION_FAILED = "reconnection_failed"
    CONNECTION_CLOSED = "connection_closed"


class ConnectionEventListener:
    """Listener for connection events.

    This class defines the interface for connection event listeners.
    """

    def on_event(self, event_type: str, connection: Any, **kwargs) -> None:
        """Handle a connection event.

        Args:
            event_type: The type of event
            connection: The connection that emitted the event
            **kwargs: Additional event data

        """
        pass


class ConnectionEventEmitter:
    """Emitter for connection events.

    This class provides methods for registering listeners and emitting events.

    Attributes:
        listeners: List of registered event listeners

    """

    def __init__(self) -> None:
        """Initialize a new ConnectionEventEmitter."""
        self.listeners: List[ConnectionEventListener] = []

    def add_listener(self, listener: ConnectionEventListener) -> None:
        """Add a listener for connection events.

        Args:
            listener: The listener to add

        """
        if listener not in self.listeners:
            self.listeners.append(listener)

    def remove_listener(self, listener: ConnectionEventListener) -> None:
        """Remove a listener for connection events.

        Args:
            listener: The listener to remove

        """
        if listener in self.listeners:
            self.listeners.remove(listener)

    def emit_event(self, event_type: str, connection: Any, **kwargs) -> None:
        """Emit a connection event.

        Args:
            event_type: The type of event
            connection: The connection that emitted the event
            **kwargs: Additional event data

        """
        for listener in self.listeners:
            try:
                listener.on_event(event_type, connection, **kwargs)
            except Exception as e:
                logger.warning(f"Error in connection event listener: {str(e)}")


class OperationQueue:
    """Queue for operations during reconnection with backpressure and metrics.

    This class manages a queue of operations that are waiting for a connection
    to be reestablished. Once the connection is restored, the operations are
    executed in the order they were queued.

    Attributes:
        sync_operations: Queue of synchronous operations
        async_operations: Queue of asynchronous operations
        is_reconnecting: Whether the connection is currently reconnecting
        reconnection_event: Event that is set when reconnection is complete
        async_reconnection_event: Asyncio event that is set when reconnection is complete

    """

    def __init__(self, maxsize: int = 0, drop_policy: str = "block") -> None:
        """Initialize a new OperationQueue.

        Args:
            maxsize: Maximum queued operations per list (0 = unbounded)
            drop_policy: One of 'block' | 'drop_oldest' | 'error'

        """
        self.sync_operations: List[Tuple[Callable, List, Dict]] = []
        self.async_operations: List[Tuple[Callable, List, Dict]] = []
        self.is_reconnecting = False
        self.reconnection_event = Event()
        self.async_reconnection_event = asyncio.Event()
        self.maxsize = max(0, int(maxsize))
        self.drop_policy = drop_policy
        # Metrics
        self.metrics = {
            "queued": 0,
            "drained": 0,
            "dropped": 0,
        }

    def start_reconnection(self) -> None:
        """Start the reconnection process.

        This method marks the connection as reconnecting and clears the
        reconnection events.
        """
        self.is_reconnecting = True
        self.reconnection_event.clear()
        self.async_reconnection_event.clear()

    def end_reconnection(self) -> None:
        """End the reconnection process.

        This method marks the connection as no longer reconnecting and sets
        the reconnection events.
        """
        self.is_reconnecting = False
        self.reconnection_event.set()
        self.async_reconnection_event.set()

    def queue_operation(
        self, operation: Callable, args: List = None, kwargs: Dict = None
    ) -> None:
        """Queue a synchronous operation.

        Args:
            operation: The operation to queue
            args: The positional arguments for the operation
            kwargs: The keyword arguments for the operation

        """
        if args is None:
            args = []
        if kwargs is None:
            kwargs = {}

        # Enforce backpressure policy for sync operations
        if self.maxsize and len(self.sync_operations) >= self.maxsize:
            if self.drop_policy == "drop_oldest":
                self.sync_operations.pop(0)
                self.metrics["dropped"] += 1
            elif self.drop_policy == "error":
                self.metrics["dropped"] += 1
                raise RuntimeError("OperationQueue full (sync) and drop_policy=error")
            elif self.drop_policy == "block":
                # Busy-wait simple block until space available
                while len(self.sync_operations) >= self.maxsize:
                    time.sleep(0.01)
        self.sync_operations.append((operation, args, kwargs))
        self.metrics["queued"] += 1

    def queue_async_operation(
        self, operation: Callable, args: List = None, kwargs: Dict = None
    ) -> None:
        """Queue an asynchronous operation.

        Args:
            operation: The operation to queue
            args: The positional arguments for the operation
            kwargs: The keyword arguments for the operation

        """
        if args is None:
            args = []
        if kwargs is None:
            kwargs = {}

        # Enforce backpressure policy for async operations
        if self.maxsize and len(self.async_operations) >= self.maxsize:
            if self.drop_policy == "drop_oldest":
                self.async_operations.pop(0)
                self.metrics["dropped"] += 1
            elif self.drop_policy == "error":
                self.metrics["dropped"] += 1
                raise RuntimeError("OperationQueue full (async) and drop_policy=error")
            elif self.drop_policy == "block":
                # Busy-wait simple block until space available
                # Use asyncio.sleep if running in an event loop
                async def _spin():
                    while len(self.async_operations) >= self.maxsize:
                        await asyncio.sleep(0.01)

                try:
                    loop = asyncio.get_running_loop()
                    loop.create_task(
                        _spin()
                    ).cancel()  # schedule/cancel just to ensure loop exists
                except RuntimeError:
                    # No running loop; fallback to time.sleep
                    while len(self.async_operations) >= self.maxsize:
                        time.sleep(0.01)
        self.async_operations.append((operation, args, kwargs))
        self.metrics["queued"] += 1

    def execute_queued_operations(self) -> None:
        """Execute all queued synchronous operations."""
        operations = self.sync_operations
        self.sync_operations = []

        for operation, args, kwargs in operations:
            try:
                operation(*args, **kwargs)
            except Exception as e:
                logger.error(f"Error executing queued operation: {str(e)}")
        self.metrics["drained"] += len(operations)

    async def execute_queued_async_operations(self) -> None:
        """Execute all queued asynchronous operations."""
        operations = self.async_operations
        self.async_operations = []

        for operation, args, kwargs in operations:
            try:
                await operation(*args, **kwargs)
            except Exception as e:
                logger.error(f"Error executing queued async operation: {str(e)}")
        self.metrics["drained"] += len(operations)

    def wait_for_reconnection(self, timeout: Optional[float] = None) -> bool:
        """Wait for reconnection to complete.

        Args:
            timeout: Maximum time to wait in seconds

        Returns:
            True if reconnection completed, False if timed out

        """
        if not self.is_reconnecting:
            return True

        return self.reconnection_event.wait(timeout)

    async def wait_for_async_reconnection(
        self, timeout: Optional[float] = None
    ) -> bool:
        """Wait for reconnection to complete asynchronously.

        Args:
            timeout: Maximum time to wait in seconds

        Returns:
            True if reconnection completed, False if timed out

        """
        if not self.is_reconnecting:
            return True

        try:
            if timeout is not None:
                await asyncio.wait_for(self.async_reconnection_event.wait(), timeout)
            else:
                await self.async_reconnection_event.wait()
            return True
        except asyncio.TimeoutError:
            return False


class ReconnectionStrategy:
    """Strategy for reconnecting to the database.

    This class provides methods for reconnecting to the database with
    configurable retry limits and backoff strategies.

    Attributes:
        max_attempts: Maximum number of reconnection attempts
        initial_delay: Initial delay in seconds between reconnection attempts
        max_delay: Maximum delay in seconds between reconnection attempts
        backoff_factor: Backoff multiplier for reconnection delay

    """

    def __init__(
        self,
        max_attempts: int = 10,
        initial_delay: float = 1.0,
        max_delay: float = 60.0,
        backoff_factor: float = 2.0,
    ) -> None:
        """Initialize a new ReconnectionStrategy.

        Args:
            max_attempts: Maximum number of reconnection attempts
            initial_delay: Initial delay in seconds between reconnection attempts
            max_delay: Maximum delay in seconds between reconnection attempts
            backoff_factor: Backoff multiplier for reconnection delay

        """
        self.max_attempts = max(1, max_attempts)
        self.initial_delay = max(0.1, initial_delay)
        self.max_delay = max(self.initial_delay, max_delay)
        self.backoff_factor = max(1.0, backoff_factor)

    def get_delay(self, attempt: int) -> float:
        """Get the delay for a reconnection attempt.

        Args:
            attempt: The reconnection attempt number (0-based)

        Returns:
            The delay in seconds for the reconnection attempt

        """
        delay = self.initial_delay * (self.backoff_factor**attempt)
        return min(delay, self.max_delay)


class RetryStrategy:
    """Strategy for retrying operations with exponential backoff.

    This class provides methods for retrying operations with configurable
    retry limits and backoff strategies.

    Attributes:
        retry_limit: Maximum number of retries
        retry_delay: Initial delay in seconds between retries
        retry_backoff: Backoff multiplier for retry delay

    """

    def __init__(
        self, retry_limit: int = 3, retry_delay: float = 1.0, retry_backoff: float = 2.0
    ) -> None:
        """Initialize a new RetryStrategy.

        Args:
            retry_limit: Maximum number of retries
            retry_delay: Initial delay in seconds between retries
            retry_backoff: Backoff multiplier for retry delay

        """
        self.retry_limit = max(0, retry_limit)
        self.retry_delay = max(0.1, retry_delay)
        self.retry_backoff = max(1.0, retry_backoff)

    def get_retry_delay(self, attempt: int) -> float:
        """Get the delay for a retry attempt.

        Args:
            attempt: The retry attempt number (0-based)

        Returns:
            The delay in seconds for the retry attempt

        """
        return self.retry_delay * (self.retry_backoff**attempt)

    def should_retry(self, attempt: int, exception: Exception) -> bool:
        """Determine whether to retry an operation.

        Args:
            attempt: The retry attempt number (0-based)
            exception: The exception that caused the operation to fail

        Returns:
            True if the operation should be retried, False otherwise

        """
        # Don't retry if we've reached the retry limit
        if attempt >= self.retry_limit:
            return False

        # Determine whether the exception is retryable
        # For now, we'll retry on all exceptions, but in a real implementation
        # you might want to be more selective
        return True

    def execute_with_retry(self, operation: Callable[[], Any]) -> Any:
        """Execute an operation with retry.

        Args:
            operation: The operation to execute

        Returns:
            The result of the operation

        Raises:
            Exception: If the operation fails after all retries

        """
        last_exception = None

        for attempt in range(self.retry_limit + 1):
            try:
                return operation()
            except Exception as e:
                last_exception = e

                if not self.should_retry(attempt, e):
                    break

                # Calculate the delay for this retry attempt
                delay = self.get_retry_delay(attempt)

                logger.warning(
                    f"Operation failed: {str(e)}. Retrying in {delay:.2f} seconds (attempt {attempt + 1}/{self.retry_limit + 1})..."
                )

                # Wait before retrying
                time.sleep(delay)

        # If we get here, all retries failed
        if last_exception:
            logger.error(
                f"Operation failed after {self.retry_limit + 1} attempts: {str(last_exception)}"
            )
            raise last_exception

        # This should never happen, but just in case
        raise RuntimeError("Operation failed for unknown reason")

    async def execute_with_retry_async(self, operation: Callable[[], Any]) -> Any:
        """Execute an asynchronous operation with retry.

        Args:
            operation: The asynchronous operation to execute

        Returns:
            The result of the operation

        Raises:
            Exception: If the operation fails after all retries

        """
        last_exception = None

        for attempt in range(self.retry_limit + 1):
            try:
                return await operation()
            except Exception as e:
                last_exception = e

                if not self.should_retry(attempt, e):
                    break

                # Calculate the delay for this retry attempt
                delay = self.get_retry_delay(attempt)

                logger.warning(
                    f"Async operation failed: {str(e)}. Retrying in {delay:.2f} seconds (attempt {attempt + 1}/{self.retry_limit + 1})..."
                )

                # Wait before retrying
                await asyncio.sleep(delay)

        # If we get here, all retries failed
        if last_exception:
            logger.error(
                f"Async operation failed after {self.retry_limit + 1} attempts: {str(last_exception)}"
            )
            raise last_exception

        # This should never happen, but just in case
        raise RuntimeError("Async operation failed for unknown reason")


def parse_connection_string(connection_string: str) -> Dict[str, Any]:
    """Parse a connection string into a dictionary of connection parameters.

    Supports the following formats:
    - surrealdb://user:pass@host:port/namespace/database?param1=value1&param2=value2 (maps to ws://)
    - wss://user:pass@host:port/namespace/database?param1=value1&param2=value2
    - ws://user:pass@host:port/namespace/database?param1=value1&param2=value2
    - http://user:pass@host:port/namespace/database?param1=value1&param2=value2
    - https://user:pass@host:port/namespace/database?param1=value1&param2=value2

    Connection string parameters:
    - pool_size: Maximum number of connections in the pool (default: 10)
    - max_idle_time: Maximum time in seconds a connection can be idle before being closed (default: 60)
    - connect_timeout: Timeout in seconds for establishing a connection (default: 30)
    - operation_timeout: Timeout in seconds for operations (default: 30)
    - retry_limit: Maximum number of retries for failed operations (default: 3)
    - retry_delay: Initial delay in seconds between retries (default: 1)
    - retry_backoff: Backoff multiplier for retry delay (default: 2)
    - validate_on_borrow: Whether to validate connections when borrowing from the pool (default: true)

    Args:
        connection_string: The connection string to parse

    Returns:
        A dictionary containing the parsed connection parameters

    Raises:
        ValueError: If the connection string is invalid

    """
    # Validate the connection string
    if not connection_string:
        raise ValueError("Connection string cannot be empty")

    # Check if the connection string starts with a supported protocol
    supported_protocols = [
        "surrealdb://",
        "wss://",
        "ws://",
        "http://",
        "https://",
        "mem://",
        "memory://",
        "surrealkv://",
        "surrealkv+versioned://",
        "file://",
    ]
    protocol_match = False
    for protocol in supported_protocols:
        if connection_string.startswith(protocol):
            protocol_match = True
            break

    if not protocol_match:
        raise ValueError(
            f"Connection string must start with one of: {', '.join(supported_protocols)}"
        )

    # Parse the connection string using urllib.parse
    try:
        parsed_url = urllib.parse.urlparse(connection_string)

        # Extract the components
        scheme = parsed_url.scheme
        netloc = parsed_url.netloc
        path = parsed_url.path.strip("/")
        query = parsed_url.query

        # Handle embedded schemes which might not have host/port/auth in the same way
        if scheme in ("mem", "memory", "surrealkv", "surrealkv+versioned", "file"):
            # For these, we might just want to preserve the full URL or handle path specifically
            # But we typically don't have user:pass@host:port unless it's surrealdb's quirky format
            # SDK 1.0.7+ handles these directly.
            # We should extract query params and return the URL as is or slightly normalized.

            # Parse query parameters
            params = {}
            if query:
                query_params = urllib.parse.parse_qs(query)
                for key, values in query_params.items():
                    if len(values) == 1:
                        value = values[0]
                        if value.lower() == "true":
                            params[key] = True
                        elif value.lower() == "false":
                            params[key] = False
                        elif value.isdigit():
                            params[key] = int(value)
                        elif re.match(r"^-?\d+(\.\d+)?$", value):
                            params[key] = float(value)
                        else:
                            params[key] = value
                    else:
                        params[key] = values

            return {
                "url": connection_string.split("?")[
                    0
                ],  # Strip query params from URL passed to SDK if SDK expects them separately?
                # Actually SDK factory usually takes full URL.
                # But BaseSurrealEngineConnection might need clean URL.
                # Let's pass the full base URL (scheme://path) and params separate?
                # connection.py usually passes "url" to factory.
                "namespace": None,  # Embedded typically doesn't use these or handles them differently
                "database": None,
                "username": None,
                "password": None,
                **params,
            }

        # Parse the netloc to get username, password, host, and port
        username = None
        password = None
        if "@" in netloc:
            auth, netloc = netloc.split("@", 1)
            if ":" in auth:
                username, password = auth.split(":", 1)
                username = urllib.parse.unquote(username)
                password = urllib.parse.unquote(password)
            else:
                username = urllib.parse.unquote(auth)

        # Parse host and port
        host = netloc
        port = None
        if ":" in netloc:
            # Check for ipv6 or multiple colons? urllib usually handles this but simple split might fail
            # Assuming standard host:port for now
            host, port_str = netloc.rsplit(":", 1)
            try:
                port = int(port_str)
            except ValueError:
                # Could be IPv6 without brackets or something else
                pass

        # Parse namespace and database from path
        namespace = None
        database = None
        path_parts = path.split("/")
        if len(path_parts) >= 1 and path_parts[0]:
            namespace = path_parts[0]
        if len(path_parts) >= 2 and path_parts[1]:
            database = path_parts[1]

        # Parse query parameters
        params = {}
        if query:
            query_params = urllib.parse.parse_qs(query)
            for key, values in query_params.items():
                if len(values) == 1:
                    # Try to convert to appropriate types
                    value = values[0]
                    if value.lower() == "true":
                        params[key] = True
                    elif value.lower() == "false":
                        params[key] = False
                    elif value.isdigit():
                        params[key] = int(value)
                    elif re.match(r"^-?\d+(\.\d+)?$", value):
                        params[key] = float(value)
                    else:
                        params[key] = value
                else:
                    params[key] = values

        # Construct the URL
        # Map the surrealdb scheme to ws scheme
        if scheme == "surrealdb":
            scheme = "ws"
        url = f"{scheme}://{host}"
        if port:
            url += f":{port}"

        # Typically regex check or simple logic for rpc
        if scheme in ("ws", "wss") and not url.endswith("/rpc"):
            url += "/rpc"

        # Build the result dictionary
        result = {
            "url": url,
            "namespace": namespace,
            "database": database,
            "username": username,
            "password": password,
            **params,
        }

        return result

    except Exception as e:
        raise ValueError(f"Failed to parse connection string: {str(e)}")


@runtime_checkable
class BaseSurrealEngineConnection(Protocol):
    """Protocol defining the interface for SurrealDB connections.

    This protocol defines the common interface that both synchronous and
    asynchronous connections must implement.
    """

    url: Optional[str]
    namespace: Optional[str]
    database: Optional[str]
    username: Optional[str]
    password: Optional[str]
    client: Any

    @property
    def db(self) -> SurrealEngine:
        """Get dynamic table accessor."""
        ...

    def is_async(self) -> bool:
        """Check if the connection is asynchronous."""
        ...


class _PoolCrudBuilder:
    """Awaitable, pool-backed CRUD builder mirroring the SDK 3.x fluent API.

    SurrealDB 3.x returns a lazy builder from ``update(id)`` / ``relate(...)``
    so callers can chain a clause (``update(id).merge(data)``). ``ConnectionPoolClient``
    can't hand back the raw SDK builder, because that builder is bound to a specific
    pooled connection that must be borrowed and returned around the single
    network round-trip.

    This proxy records the operation and its clause as a recipe, and only on
    ``await`` borrows a connection from the pool, replays ``<op>(*args).<clause>
    (data)`` against that connection's client, and returns the connection.
    Terminal clause methods (``.merge()``, ``.content()``, ``.replace()``,
    ``.patch()``) and a bare ``await`` (clause-less ``update`` / ``relate``) are supported.
    """

    __slots__ = ("_client", "_operation", "_args", "_kwargs", "_clause", "_data")

    def __init__(
        self,
        client: "ConnectionPoolClient",
        operation: str,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        self._client = client
        self._operation = operation
        self._args = args
        self._kwargs = kwargs
        self._clause: Optional[str] = None
        self._data: Any = None

    @property
    def _id(self) -> Any:
        return self._args[0] if self._args else None

    def _with_clause(self, clause: str, data: Any) -> "_PoolCrudBuilder":
        from .document import serialize_http_safe

        self._clause = clause
        self._data = serialize_http_safe(data)
        return self

    def merge(self, data: Any) -> "_PoolCrudBuilder":
        return self._with_clause("merge", data)

    def content(self, data: Any) -> "_PoolCrudBuilder":
        return self._with_clause("content", data)

    def replace(self, data: Any) -> "_PoolCrudBuilder":
        return self._with_clause("replace", data)

    def patch(self, data: Any) -> "_PoolCrudBuilder":
        return self._with_clause("patch", data)

    async def _execute(self) -> Any:
        connection, should_return = await self._client._get_connection()
        try:
            builder = getattr(connection.client, self._operation)(
                *self._args, **self._kwargs
            )
            if self._clause is not None:
                return await getattr(builder, self._clause)(self._data)
            return await builder
        finally:
            await self._client._return_connection(connection, should_return)

    def __await__(self):
        return self._execute().__await__()


class ConnectionPoolClient:
    """Client that proxies requests to connections from a connection pool.

    This class provides the same interface as the SurrealDB client but gets a connection
    from the pool for each operation and returns it when done.

    Attributes:
        pool: The connection pool to get connections from

    """

    def __init__(self, pool: "AsyncConnectionPool") -> None:
        """Initialize a new ConnectionPoolClient.

        Args:
            pool: The connection pool to get connections from

        """
        self.pool = pool

    async def _get_connection(self) -> Tuple[Any, bool]:
        """Get a connection, either from the transaction context or the pool."""
        txn_conn = _current_transaction_connection.get()
        if txn_conn:
            return txn_conn, False
        conn = await self.pool.get_connection()
        return conn, True

    async def _return_connection(self, connection: Any, should_return: bool) -> None:
        """Return a connection if it was borrowed from the pool."""
        if should_return:
            await self.pool.return_connection(connection)

    async def _execute_with_reauth(
        self, operation_name: str, *args: Any, **kwargs: Any
    ) -> Any:
        connection, should_return = await self._get_connection()
        try:
            try:
                if connection.client is None:
                    raise AttributeError("'NoneType' object")
                operation = getattr(connection.client, operation_name)
                return await operation(*args, **kwargs)
            except Exception as e:
                error_msg = str(e).lower()
                _is_connection_error = (
                    ConnectionUnavailableError is not None
                    and isinstance(e, ConnectionUnavailableError)
                )
                _is_transport_error = (
                    TransportError is not None and isinstance(e, TransportError)
                )
                _is_auth_error = (
                    operation_name not in ("authenticate", "signin")
                    and (
                        (
                            NotAllowedError is not None
                            and isinstance(e, NotAllowedError)
                        )
                        or (
                            HttpStatusError is not None
                            and isinstance(e, HttpStatusError)
                            and getattr(e, "status", 0) in (401, 403)
                        )
                    )
                )
                if _is_connection_error or _is_transport_error or _is_auth_error:
                    logger.warning(
                        f"Connection issue or session expiration detected ({error_msg}). Attempting to recover."
                    )
                    if getattr(connection, "client", None) is None:
                        await connection.connect()
                    else:
                        if self.pool.token:
                            await connection.client.authenticate(self.pool.token)
                        elif self.pool.username and self.pool.password:
                            await connection.client.signin(
                                {
                                    "username": self.pool.username,
                                    "password": self.pool.password,
                                }
                            )
                    operation = getattr(connection.client, operation_name)
                    return await operation(*args, **kwargs)
                raise
        finally:
            await self._return_connection(connection, should_return)

    async def create(self, collection: str, data: Dict[str, Any]) -> Any:
        """Create a new record in the database."""
        with _maybe_span(
            "surreal.query",
            {
                "db.system": "surrealdb",
                "db.name": self.pool.database,
                "db.namespace": self.pool.namespace,
                "db.operation": "create",
                "db.collection": collection,
            },
        ):
            from .document import serialize_http_safe

            data = serialize_http_safe(data)
            return await self._execute_with_reauth("create", collection, data)

    async def upsert(self, collection: str, data: Dict[str, Any]) -> Any:
        """Upsert a record in the database."""
        with _maybe_span(
            "surreal.query",
            {
                "db.system": "surrealdb",
                "db.name": self.pool.database,
                "db.operation": "upsert",
                "db.collection": collection,
            },
        ):
            from .document import serialize_http_safe

            data = serialize_http_safe(data)
            return await self._execute_with_reauth("upsert", collection, data)

    async def merge(self, id: str, data: Dict[str, Any]) -> Any:
        """Merge data into an existing record in the database."""
        with _maybe_span(
            "surreal.query",
            {
                "db.system": "surrealdb",
                "db.name": self.pool.database,
                "db.namespace": self.pool.namespace,
                "db.operation": "merge",
                "db.record": id,
            },
        ):
            from .document import serialize_http_safe

            data = serialize_http_safe(data)
            # SDK 3.x: merge() removed from connections, use update().merge()
            connection, should_return = await self._get_connection()
            try:
                return await connection.client.update(id).merge(data)
            finally:
                await self._return_connection(connection, should_return)

    def update(self, id: str, data: Optional[Dict[str, Any]] = None) -> Any:
        """Update an existing record in the database.

        Two call styles are supported, matching the SDK 3.x client:

        - Eager: ``await client.update(id, data)`` runs ``UPDATE id CONTENT $data``.
        - Fluent: ``await client.update(id).merge(data)`` (or ``.content()`` /
          ``.replace()`` / ``.patch()``) defers the clause. Omit ``data`` to get
          the builder.

        Returns a ``_PoolCrudBuilder`` (fluent form) or an awaitable (eager form).
        """
        if data is None:
            return _PoolCrudBuilder(self, "update", id)
        return self._update_eager(id, data)

    async def _update_eager(self, id: str, data: Dict[str, Any]) -> Any:
        with _maybe_span(
            "surreal.query",
            {
                "db.system": "surrealdb",
                "db.name": self.pool.database,
                "db.namespace": self.pool.namespace,
                "db.operation": "update",
            },
        ):
            from .document import serialize_http_safe

            data = serialize_http_safe(data)
            return await self._execute_with_reauth("update", id, data)

    async def delete(self, id: str) -> Any:
        """Delete a record from the database."""
        return await self._execute_with_reauth("delete", id)

    async def select(self, id: str) -> Any:
        """Select a record from the database."""
        return await self._execute_with_reauth("select", id)

    async def query(self, query: str, params: Optional[Dict[str, Any]] = None) -> Any:
        """Execute a query against the database.

        Args:
            query: The SurrealQL query string to execute
            params: Optional parameter bindings (e.g. ``{"vec": [0.1, 0.2, ...]}``)
                Values are sanitized through ``serialize_http_safe`` before being
                forwarded to the SDK, ensuring ``TrackedList`` and other wrappers
                are converted to plain Python types for reliable CBOR/JSON encoding.
        """
        if params is not None:
            from .document import serialize_http_safe

            params = serialize_http_safe(params)
            return await self._execute_with_reauth("query", query, params)
        return await self._execute_with_reauth("query", query)

    async def insert(
        self, collection: str, data: List[Dict[str, Any]], **kwargs: Any
    ) -> Any:
        """Insert multiple records into the database."""
        with _maybe_span(
            "surreal.query",
            {
                "db.system": "surrealdb",
                "db.name": self.pool.database,
                "db.namespace": self.pool.namespace,
                "db.operation": "insert",
                "db.collection": collection,
                "db.row_count": len(data) if isinstance(data, list) else 1,
            },
        ):
            from .document import serialize_http_safe

            data = (
                [serialize_http_safe(d) for d in data]
                if isinstance(data, list)
                else serialize_http_safe(data)
            )
            return await self._execute_with_reauth("insert", collection, data, **kwargs)

    def relate(
        self, from_: Any, edge: str, to: Any, data: Optional[Dict[str, Any]] = None
    ) -> Any:
        """Create a graph relation between records (eager or fluent builder)."""
        if data is None:
            return _PoolCrudBuilder(self, "relate", from_, edge, to)
        from .document import serialize_http_safe

        return self._execute_with_reauth(
            "relate", from_, edge, to, serialize_http_safe(data)
        )

    async def signin(self, credentials: Dict[str, str]) -> Any:
        """Sign in to the database."""
        return await self._execute_with_reauth("signin", credentials)

    async def authenticate(self, token: str) -> Any:
        """Authenticate to the database with a token."""
        self.pool.token = token
        return await self._execute_with_reauth("authenticate", token)

    async def use(self, namespace: str, database: str) -> Any:
        """Use a specific namespace and database."""
        return await self._execute_with_reauth("use", namespace, database)

    async def close(self) -> None:
        """Close the connection pool."""
        await self.pool.close()


class ConnectionRegistry:
    """Global connection registry for SurrealDB.

    This class provides a centralized registry for managing database connections.
    It allows setting a default connection and registering named connections
    that can be retrieved throughout the application.

    Attributes:
        _default_async_connection: The default async connection to use when none is specified
        _default_sync_connection: The default sync connection to use when none is specified
        _async_connections: Dictionary of named async connections
        _sync_connections: Dictionary of named sync connections

    """

    _default_async_connection: Optional["SurrealEngineAsyncConnection"] = None
    _default_sync_connection: Optional["SurrealEngineSyncConnection"] = None
    _default_sync_manager: Optional[Any] = None
    _async_connections: Dict[str, "SurrealEngineAsyncConnection"] = {}
    _sync_connections: Dict[str, "SurrealEngineSyncConnection"] = {}

    @classmethod
    def set_default_async_connection(
        cls, connection: "SurrealEngineAsyncConnection"
    ) -> None:
        """Set the default async connection.

        Args:
            connection: The async connection to set as default

        """
        cls._default_async_connection = connection

    @classmethod
    def set_default_sync_connection(
        cls, connection: "SurrealEngineSyncConnection"
    ) -> None:
        """Set the default sync connection.

        Args:
            connection: The sync connection to set as default

        """
        cls._default_sync_connection = connection

    @classmethod
    def set_default_connection(
        cls,
        connection: Union[
            "SurrealEngineAsyncConnection", "SurrealEngineSyncConnection"
        ],
    ) -> None:
        """Set the default connection based on its type.

        Args:
            connection: The connection to set as default

        """
        if isinstance(connection, SurrealEngineAsyncConnection):
            cls.set_default_async_connection(connection)
        elif isinstance(connection, SurrealEngineSyncConnection):
            cls.set_default_sync_connection(connection)
        else:
            raise TypeError(f"Unsupported connection type: {type(connection)}")

    @classmethod
    def has_default_async_connection(cls) -> bool:
        """Check if a default async connection has been set.

        Returns:
            True if a default async connection exists, False otherwise
        """
        return cls._default_async_connection is not None

    @classmethod
    def has_default_sync_connection(cls) -> bool:
        """Check if a default sync connection has been set.

        Returns:
            True if a default sync connection exists, False otherwise
        """
        return cls._default_sync_connection is not None

    @classmethod
    def get_default_async_connection(cls) -> "SurrealEngineAsyncConnection":
        """Get the default async connection.

        Returns:
            The default async connection

        Raises:
            RuntimeError: If no default async connection has been set

        """
        if cls._default_async_connection is None:
            raise RuntimeError(
                "No default async connection has been set. Call set_default_async_connection() first."
            )
        return cls._default_async_connection

    @classmethod
    def get_default_sync_connection(cls) -> "SurrealEngineSyncConnection":
        """Get the default sync connection.

        Returns:
            The default sync connection

        Raises:
            RuntimeError: If no default sync connection has been set

        """
        if cls._default_sync_connection is None:
            raise RuntimeError(
                "No default sync connection has been set. Call set_default_sync_connection() first."
            )
        return cls._default_sync_connection

    @classmethod
    def get_default_connection(
        cls, async_mode: Optional[bool] = True
    ) -> Union["SurrealEngineAsyncConnection", "SurrealEngineSyncConnection"]:
        """Get the default connection based on the mode.

        Args:
            async_mode: Whether to get the async (True) or sync (False) connection.
                       If None, tries to get the async connection first, then sync.

        Returns:
            The default connection of the requested type (or available type if None)

        Raises:
            RuntimeError: If no default connection is found
        """
        if async_mode is None:
            # Auto-detect: prefer async, then sync
            if cls._default_async_connection is not None:
                return cls._default_async_connection
            if cls._default_sync_connection is not None:
                return cls._default_sync_connection
            # If neither is set, let get_default_async_connection raise the error
            return cls.get_default_async_connection()

        if async_mode:
            return cls.get_default_async_connection()
        else:
            return cls.get_default_sync_connection()

    @classmethod
    def set_default_sync_manager(cls, manager: Any) -> None:
        """Set the default SyncManager used for freshness-based routing."""
        cls._default_sync_manager = manager

    @classmethod
    def get_default_sync_manager(cls) -> Optional[Any]:
        """Get the default SyncManager if configured."""
        return cls._default_sync_manager

    @classmethod
    def add_async_connection(
        cls, name: str, connection: "SurrealEngineAsyncConnection"
    ) -> None:
        """Add a named async connection to the registry.

        Args:
            name: The name to register the connection under
            connection: The async connection to register

        """
        cls._async_connections[name] = connection

    @classmethod
    def add_sync_connection(
        cls, name: str, connection: "SurrealEngineSyncConnection"
    ) -> None:
        """Add a named sync connection to the registry.

        Args:
            name: The name to register the connection under
            connection: The sync connection to register

        """
        cls._sync_connections[name] = connection

    @classmethod
    def add_connection(
        cls,
        name: str,
        connection: Union[
            "SurrealEngineAsyncConnection", "SurrealEngineSyncConnection"
        ],
    ) -> None:
        """Add a named connection to the registry based on its type.

        Args:
            name: The name to register the connection under
            connection: The connection to register

        """
        if isinstance(connection, SurrealEngineAsyncConnection):
            cls.add_async_connection(name, connection)
        elif isinstance(connection, SurrealEngineSyncConnection):
            cls.add_sync_connection(name, connection)
        else:
            raise TypeError(f"Unsupported connection type: {type(connection)}")

    @classmethod
    def get_async_connection(cls, name: str) -> "SurrealEngineAsyncConnection":
        """Get a named async connection from the registry.

        Args:
            name: The name of the async connection to retrieve

        Returns:
            The requested async connection

        Raises:
            KeyError: If no async connection with the given name exists

        """
        if name not in cls._async_connections:
            raise KeyError(f"No async connection named '{name}' exists.")
        return cls._async_connections[name]

    @classmethod
    def get_sync_connection(cls, name: str) -> "SurrealEngineSyncConnection":
        """Get a named sync connection from the registry.

        Args:
            name: The name of the sync connection to retrieve

        Returns:
            The requested sync connection

        Raises:
            KeyError: If no sync connection with the given name exists

        """
        if name not in cls._sync_connections:
            raise KeyError(f"No sync connection named '{name}' exists.")
        return cls._sync_connections[name]

    @classmethod
    def get_connection(
        cls, name: str, async_mode: Optional[bool] = None
    ) -> Union["SurrealEngineAsyncConnection", "SurrealEngineSyncConnection"]:
        """Get a named connection from the registry based on the mode.

        Args:
            name: The name of the connection to retrieve
            async_mode: Whether to get an async or sync connection.
                       If None, attempts async first, then sync.

        Returns:
            The requested connection of the requested type

        Raises:
            KeyError: If no connection of the requested type with the given name exists

        """
        if async_mode is None:
            if name in cls._async_connections:
                return cls._async_connections[name]
            if name in cls._sync_connections:
                return cls._sync_connections[name]
            raise KeyError(f"No connection named '{name}' found in async or sync registries.")
        if async_mode:
            return cls.get_async_connection(name)
        return cls.get_sync_connection(name)


#: SDK 3.x async methods that return a lazy *builder* synchronously rather than a
#: coroutine. These must not be wrapped in a coroutine or fluent chains such as
#: ``update(id).merge(data)`` break with "'coroutine' object has no attribute ...".
_ASYNC_BUILDER_METHODS = frozenset(
    {"query", "select", "create", "update", "upsert", "insert", "delete", "relate"}
)


class _AsyncBuilderProxy:
    """Awaitable proxy that defers SDK 3.x builder execution.

    SurrealDB 3.x returns lazy builders from ``query``/``create``/``update``/etc.
    so callers can chain (``update(id).merge(data)``). The reconnect wrapper
    cannot simply ``await`` the call, because that would execute it eagerly and
    also hide the builder's fluent methods behind a coroutine.

    Instead this proxy records the root call plus every chained call as a
    *recipe*. On ``await`` the recipe is replayed against the current underlying
    client and executed. If a recoverable transport/auth error occurs, the
    connection is recovered and the recipe is replayed from scratch against the
    new client, preserving the wrapper's retry guarantees.
    """

    __slots__ = ("_wrapper", "_root", "_chain")

    def __init__(self, wrapper: "AsyncSurrealClientWrapper", root, chain):
        self._wrapper = wrapper
        self._root = root  # (name, args, kwargs)
        self._chain = chain  # tuple of (name, args, kwargs)

    def rows(self, *args, **kwargs):
        """Return the SDK 3.0.0 ``AsyncRows`` stream for this builder."""
        client = getattr(self._wrapper._connection, "_actual_client", None)
        if client is None:
            raise AttributeError("'NoneType' object has no attribute 'rows'")
        return self._build(client).rows(*args, **kwargs)

    def statements(self, *args, **kwargs):
        """Return the SDK 3.0.0 statement stream for this query builder."""
        client = getattr(self._wrapper._connection, "_actual_client", None)
        if client is None:
            raise AttributeError("'NoneType' object has no attribute 'statements'")
        return self._build(client).statements(*args, **kwargs)

    def stream(self, *args, **kwargs):
        """Return the SDK 3.0.0 low-level frame stream for this query builder."""
        client = getattr(self._wrapper._connection, "_actual_client", None)
        if client is None:
            raise AttributeError("'NoneType' object has no attribute 'stream'")
        return self._build(client).stream(*args, **kwargs)

    def __aiter__(self):
        return self.rows().__aiter__()

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def _step(*args, **kwargs):
            return _AsyncBuilderProxy(
                self._wrapper, self._root, self._chain + ((name, args, kwargs),)
            )

        return _step

    def _build(self, client):
        """Replay the recorded recipe against ``client``."""
        name, args, kwargs = self._root
        obj = getattr(client, name)(*args, **kwargs)
        for step_name, step_args, step_kwargs in self._chain:
            prev = obj
            obj = getattr(obj, step_name)(*step_args, **step_kwargs)
            if obj is not prev and hasattr(prev, "_launched"):
                prev._launched = True
        return obj

    def __await__(self):
        return self._wrapper._invoke(self._root[0], self._build).__await__()

    def __repr__(self) -> str:
        chain = "".join(f".{n}(...)" for n, _, _ in self._chain)
        return f"<_AsyncBuilderProxy {self._root[0]}(...){chain}>"


class AsyncSurrealClientWrapper:
    """Wrapper for surrealdb.AsyncSurreal that handles auto-reconnection and re-authentication on failures."""

    def __init__(self, connection: "SurrealEngineAsyncConnection"):
        self._connection = connection

    async def _invoke(self, item: str, thunk):
        """Call ``thunk(client)`` with reconnect/re-auth retry.

        ``thunk`` receives the live underlying client and returns either an
        awaitable (coroutine or builder) or a plain value. It must be replayable:
        on recovery it is called again against the refreshed client.
        """
        try:
            if getattr(self._connection, "_actual_client", None) is None:
                raise AttributeError("'NoneType' object")
            result = thunk(self._connection._actual_client)
            return await result if inspect.isawaitable(result) else result
        except Exception as e:
            error_msg = str(e).lower()
            is_transport_error = (
                TransportError is not None and isinstance(e, TransportError)
            ) or (
                ConnectionUnavailableError is not None
                and isinstance(e, ConnectionUnavailableError)
            )
            is_session_expired = (
                item not in ("authenticate", "signin", "close")
                and ServerError is not None
                and isinstance(e, ServerError)
                and any(
                    kw in error_msg
                    for kw in ["expired", "unauthenticated", "iam", "authentication"]
                )
            )
            if is_transport_error or is_session_expired:
                logger.warning(
                    f"Recoverable error ({type(e).__name__}). Attempting recovery."
                )
                if is_transport_error:
                    # Full reconnect (close + reopen), but NEVER for embedded
                    if self._connection.url and _is_embedded_url(self._connection.url):
                        raise
                    await self._connection.connect()
                else:
                    # Auth-only: re-authenticate without reconnecting
                    if self._connection.token:
                        await self._connection._actual_client.authenticate(
                            self._connection.token
                        )
                    elif self._connection.username and self._connection.password:
                        await self._connection._actual_client.signin(
                            {
                                "username": self._connection.username,
                                "password": self._connection.password,
                            }
                        )
                result = thunk(self._connection._actual_client)
                return await result if inspect.isawaitable(result) else result
            raise

    def __getattr__(self, item: str):
        if _is_embedded_url(getattr(self._connection, "url", None)) and item in _EMBEDDED_UNSUPPORTED_SDK_METHODS:
            async def _unsupported(*args, **kwargs):
                _raise_embedded_unsupported(item, getattr(self._connection, "url", None))
            return _unsupported

        client = getattr(self._connection, "_actual_client", None)
        if client is not None:
            attr = getattr(client, item)
            if not callable(attr):
                return attr

        if item in _ASYNC_BUILDER_METHODS:
            # Defer execution so fluent chains (update(id).merge(data)) survive.
            def _builder_factory(*args, **kwargs):
                return _AsyncBuilderProxy(self, (item, args, kwargs), ())

            return _builder_factory

        async def wrapper(*args, **kwargs):
            return await self._invoke(
                item, lambda c: getattr(c, item)(*args, **kwargs)
            )

        return wrapper

    def query_builder(self, sql: str, vars: Optional[Dict[str, Any]] = None) -> "_AsyncBuilderProxy":
        """Return a lazy ``_AsyncBuilderProxy`` for ``query(sql, vars)``."""
        args = (sql, vars) if vars is not None else (sql,)
        return _AsyncBuilderProxy(self, ("query", args, {}), ())

    def query_stream(self, sql: str, vars: Optional[Dict[str, Any]] = None, **kwargs: Any) -> Any:
        """Return the SDK 3.0.0 ``AsyncRows`` stream for ``query(sql, vars).rows(**kwargs)``."""
        return self.query_builder(sql, vars).rows(**kwargs)

    def select_stream(self, record: Any, **kwargs: Any) -> Any:
        """Return the SDK 3.0.0 ``AsyncRows`` stream for ``select(record).rows(**kwargs)``."""
        return _AsyncBuilderProxy(self, ("select", (record,), {}), ()).rows(**kwargs)

    def timeout(self, seconds: Optional[float]) -> Any:
        """Return a context manager overriding the per-request timeout on the underlying client."""
        client = getattr(self._connection, "_actual_client", None)
        if client is not None and hasattr(client, "timeout"):
            return client.timeout(seconds)
        from contextlib import nullcontext

        return nullcontext()


def _is_sync_builder(obj: Any) -> bool:
    """True if ``obj`` is a lazy SDK 3.x builder awaiting a terminal call.

    Sync ``update()``/``upsert()`` return a builder; ``create()``/``delete()``/
    ``insert()``/``select()`` execute eagerly and return plain dicts/lists.
    """
    return not isinstance(obj, (dict, list, str, bytes)) and callable(
        getattr(obj, "execute", None)
    )


class _SyncBuilderProxy:
    """Retry-aware proxy over a lazy SDK 3.x sync builder.

    Sync builders defer the network call to a terminal method
    (``update(id).merge(data)``). Without this proxy that terminal call would
    run outside the wrapper's reconnect/re-auth handling. The proxy records the
    root call plus each chained call and replays the whole recipe on recovery.
    """

    __slots__ = ("_wrapper", "_root", "_chain")

    def __init__(self, wrapper: "SyncSurrealClientWrapper", root, chain):
        self._wrapper = wrapper
        self._root = root  # (name, args, kwargs)
        self._chain = chain  # tuple of (name, args, kwargs)

    def _build(self, client):
        """Replay the recorded recipe against ``client``."""
        name, args, kwargs = self._root
        obj = getattr(client, name)(*args, **kwargs)
        for step_name, step_args, step_kwargs in self._chain:
            prev = obj
            obj = getattr(obj, step_name)(*step_args, **step_kwargs)
            if obj is not prev and hasattr(prev, "_launched"):
                prev._launched = True
        return obj

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def _step(*args, **kwargs):
            def thunk(client):
                return getattr(self._build(client), name)(*args, **kwargs)

            result = self._wrapper._invoke(self._root[0], thunk)
            if _is_sync_builder(result):
                if hasattr(result, "_launched"):
                    result._launched = True
                # Intermediate step: keep proxying so the eventual terminal call
                # is still retried. Rebuilding a lazy builder does no I/O.
                return _SyncBuilderProxy(
                    self._wrapper, self._root, self._chain + ((name, args, kwargs),)
                )
            return result

        return _step

    def __iter__(self):
        with self.rows() as stream:
            yield from stream

    def __repr__(self) -> str:
        chain = "".join(f".{n}(...)" for n, _, _ in self._chain)
        return f"<_SyncBuilderProxy {self._root[0]}(...){chain}>"


class SyncSurrealClientWrapper:
    """Wrapper for surrealdb.Surreal that handles auto-reconnection and re-authentication on failures."""

    def __init__(self, connection: "SurrealEngineSyncConnection"):
        self._connection = connection

    def _invoke(self, item: str, thunk):
        """Call ``thunk(client)`` with reconnect/re-auth retry.

        ``thunk`` must be replayable: on recovery it is called again against the
        refreshed client. Builder construction is lazy and side-effect free, so
        replaying a whole builder chain is safe.
        """
        try:
            if getattr(self._connection, "_actual_client", None) is None:
                raise AttributeError("'NoneType' object")
            return thunk(self._connection._actual_client)
        except Exception as e:
            error_msg = str(e).lower()
            is_transport_error = (
                TransportError is not None and isinstance(e, TransportError)
            ) or (
                ConnectionUnavailableError is not None
                and isinstance(e, ConnectionUnavailableError)
            )
            is_session_expired = (
                item not in ("authenticate", "signin", "close")
                and ServerError is not None
                and isinstance(e, ServerError)
                and any(
                    kw in error_msg
                    for kw in ["expired", "unauthenticated", "iam", "authentication"]
                )
            )
            if is_transport_error or is_session_expired:
                logger.warning(
                    f"Recoverable error ({type(e).__name__}). Attempting recovery."
                )
                if is_transport_error:
                    # Full reconnect (close + reopen), but NEVER for embedded
                    if self._connection.url and _is_embedded_url(self._connection.url):
                        raise
                    self._connection.connect()
                else:
                    # Auth-only: re-authenticate without reconnecting
                    if self._connection.token:
                        self._connection._actual_client.authenticate(
                            self._connection.token
                        )
                    elif self._connection.username and self._connection.password:
                        self._connection._actual_client.signin(
                            {
                                "username": self._connection.username,
                                "password": self._connection.password,
                            }
                        )
                return thunk(self._connection._actual_client)
            raise

    def __getattr__(self, item: str):
        if _is_embedded_url(getattr(self._connection, "url", None)) and item in _EMBEDDED_UNSUPPORTED_SDK_METHODS:
            def _unsupported(*args, **kwargs):
                _raise_embedded_unsupported(item, getattr(self._connection, "url", None))
            return _unsupported

        client = getattr(self._connection, "_actual_client", None)
        if client is not None:
            attr = getattr(client, item)
            if not callable(attr):
                return attr

        def wrapper(*args, **kwargs):
            def thunk(c):
                result = getattr(c, item)(*args, **kwargs)
                # SDK 3.0.0: query(), select(), and delete() return a lazy builder
                # and must be executed explicitly to return plain results.
                return (
                    result.execute()
                    if item in ("query", "select", "delete") and _is_sync_builder(result)
                    else result
                )

            result = self._invoke(item, thunk)

            # Methods like update()/upsert() hand back a lazy builder awaiting a
            # terminal call (.merge(), .content(), ...). Wrap it so that terminal
            # call — the one that actually hits the network — is retried too.
            if _is_sync_builder(result):
                if hasattr(result, "_launched"):
                    result._launched = True
                return _SyncBuilderProxy(self, (item, args, kwargs), ())
            return result

        return wrapper

    def query_builder(self, sql: str, vars: Optional[Dict[str, Any]] = None) -> "_SyncBuilderProxy":
        """Return a lazy ``_SyncBuilderProxy`` for ``query(sql, vars)`` without auto-executing."""
        args = (sql, vars) if vars is not None else (sql,)
        return _SyncBuilderProxy(self, ("query", args, {}), ())

    def query_stream(self, sql: str, vars: Optional[Dict[str, Any]] = None, **kwargs: Any) -> Any:
        """Return the SDK 3.0.0 ``SyncRows`` stream for ``query(sql, vars).rows(**kwargs)``."""
        return self.query_builder(sql, vars).rows(**kwargs)

    def select_stream(self, record: Any, **kwargs: Any) -> Any:
        """Return the SDK 3.0.0 ``SyncRows`` stream for ``select(record).rows(**kwargs)``."""
        return _SyncBuilderProxy(self, ("select", (record,), {}), ()).rows(**kwargs)

    def timeout(self, seconds: Optional[float]) -> Any:
        """Return a context manager overriding the per-request timeout on the underlying client."""
        client = getattr(self._connection, "_actual_client", None)
        if client is not None and hasattr(client, "timeout"):
            return client.timeout(seconds)
        from contextlib import nullcontext

        return nullcontext()


class SurrealEngineAsyncConnection:
    """Asynchronous connection manager for SurrealDB.

    This class manages the asynchronous connection to a SurrealDB database, providing methods
    for connecting, disconnecting, and executing transactions. It also provides
    access to the database through the db property.

    Attributes:
        url: The URL of the SurrealDB server
        namespace: The namespace to use
        database: The database to use
        username: The username for authentication
        password: The password for authentication
        client: The SurrealDB async client instance or ConnectionPoolClient if pooling is used
        use_pool: Whether to use a connection pool
        pool: The connection pool if use_pool is True
        pool_size: The size of the connection pool
        max_idle_time: Maximum time in seconds a connection can be idle before being closed

    """

    def __init__(
        self,
        url: Optional[str] = None,
        namespace: Optional[str] = None,
        database: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        token: Optional[str] = None,
        name: Optional[str] = None,
        make_default: bool = False,
        use_pool: bool = False,
        pool_size: int = 10,
        max_idle_time: int = 60,
        connect_timeout: int = 30,
        operation_timeout: int = 30,
        retry_limit: int = 3,
        retry_delay: float = 1.0,
        retry_backoff: float = 2.0,
        validate_on_borrow: bool = True,
        health_check_interval: int = 30,
        register_unnamed_default: bool = True,
        reconnect: Optional[Any] = None,
        auth: Optional[Any] = None,
        renew_access: Optional[bool] = None,
        streaming: Optional[bool] = None,
        version_check: Optional[bool] = None,
        ping_interval: Optional[float] = None,
        ping_timeout: Optional[float] = None,
        sdk_timeout: Optional[float] = None,
    ) -> None:
        """Initialize a new SurrealEngineAsyncConnection.

        Args:
            url: The URL of the SurrealDB server
            namespace: The namespace to use
            database: The database to use
            username: The username for authentication
            password: The password for authentication
            name: The name to register this connection under in the registry
            make_default: Whether to set this connection as the default
            use_pool: Whether to use a connection pool
            pool_size: The size of the connection pool
            max_idle_time: Maximum time in seconds a connection can be idle before being closed
            connect_timeout: Timeout in seconds for establishing a connection
            operation_timeout: Timeout in seconds for operations
            retry_limit: Maximum number of retries for failed operations
            retry_delay: Initial delay in seconds between retries
            retry_backoff: Backoff multiplier for retry delay
            validate_on_borrow: Whether to validate connections when borrowing from the pool

        """
        self.url = url
        self.namespace = namespace
        self.database = database
        self.username = username
        self.password = password
        self.token = token
        self.client = None
        self._actual_client = None
        self.use_pool = use_pool
        self.pool = None
        self.pool_size = pool_size
        self.max_idle_time = max_idle_time
        self.connect_timeout = connect_timeout
        self.operation_timeout = operation_timeout
        self.retry_limit = retry_limit
        self.retry_delay = retry_delay
        self.retry_backoff = retry_backoff
        self.validate_on_borrow = validate_on_borrow
        self.health_check_interval = health_check_interval
        self.reconnect = reconnect
        self.auth = auth
        self.renew_access = renew_access
        self.streaming = streaming
        self.version_check = version_check
        self.ping_interval = ping_interval
        self.ping_timeout = ping_timeout
        self.sdk_timeout = sdk_timeout

        if name:
            ConnectionRegistry.add_async_connection(name, self)
        if make_default or (
            register_unnamed_default
            and name is None
            and not ConnectionRegistry.has_default_async_connection()
        ):
            ConnectionRegistry.set_default_async_connection(self)

    async def __aenter__(self) -> "SurrealEngineAsyncConnection":
        """Enter the async context manager.

        Returns:
            The connection instance

        """
        await self.connect()
        from .context import set_active_context_connection

        self._context_token = set_active_context_connection(self)
        return self

    async def __aexit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc_val: Optional[BaseException],
        exc_tb: Optional[Any],
    ) -> None:
        """Exit the async context manager.

        Args:
            exc_type: The exception type, if an exception was raised
            exc_val: The exception value, if an exception was raised
            exc_tb: The exception traceback, if an exception was raised

        """
        from .context import reset_active_context_connection

        if hasattr(self, "_context_token"):
            reset_active_context_connection(self._context_token)
        await self.disconnect()

    @property
    def db(self) -> SurrealEngine:
        """Get dynamic table accessor.

        Returns:
            A SurrealEngine instance for accessing tables dynamically

        """
        return SurrealEngine(self)

    def is_async(self) -> bool:
        """Check if the connection is asynchronous.

        Returns:
            True

        """
        return True

    def _build_sdk_kwargs(self) -> Dict[str, Any]:
        """Build keyword arguments for ``surrealdb.AsyncSurreal(url, **kwargs)``."""
        sdk_kwargs: Dict[str, Any] = {}
        for attr, kw in (
            ("streaming", "streaming"),
            ("ping_interval", "ping_interval"),
            ("ping_timeout", "ping_timeout"),
            ("sdk_timeout", "timeout"),
            ("version_check", "version_check"),
            ("reconnect", "reconnect"),
            ("auth", "auth"),
            ("renew_access", "renew_access"),
        ):
            val = getattr(self, attr, None)
            if val is not None:
                sdk_kwargs[kw] = val
        return sdk_kwargs

    def timeout(self, seconds: Optional[float]) -> Any:
        """Context manager overriding the per-request timeout on the underlying SDK 3.0.0 client."""
        if getattr(self, "client", None) is not None and hasattr(self.client, "timeout"):
            return self.client.timeout(seconds)
        if getattr(self, "_actual_client", None) is not None and hasattr(
            self._actual_client, "timeout"
        ):
            return self._actual_client.timeout(seconds)
        from contextlib import nullcontext

        return nullcontext()

    def query_stream(
        self, sql: str, vars: Optional[Dict[str, Any]] = None, **kwargs: Any
    ) -> Any:
        """Return the SDK 3.0.0 ``AsyncRows`` stream for ``query(sql, vars).rows(**kwargs)``."""
        if getattr(self, "client", None) is not None and hasattr(
            self.client, "query_stream"
        ):
            return self.client.query_stream(sql, vars, **kwargs)
        if vars is not None:
            return self.client.query(sql, vars).rows(**kwargs)
        return self.client.query(sql).rows(**kwargs)

    async def connect(self) -> Any:
        """Connect to the database.

        This method creates a new client if one doesn't exist. If use_pool is True,
        it creates a connection pool and a ConnectionPoolClient. Otherwise, it creates
        a direct connection to the database.

        Returns:
            The SurrealDB client instance or ConnectionPoolClient

        """
        if self.use_pool and not getattr(self, "client", None):
            # Create a connection pool
            self.pool = AsyncConnectionPool(
                url=self.url,
                namespace=self.namespace,
                database=self.database,
                username=self.username,
                password=self.password,
                token=self.token,
                pool_size=self.pool_size,
                max_idle_time=self.max_idle_time,
                connect_timeout=self.connect_timeout,
                operation_timeout=self.operation_timeout,
                retry_limit=self.retry_limit,
                retry_delay=self.retry_delay,
                retry_backoff=self.retry_backoff,
                validate_on_borrow=self.validate_on_borrow,
                health_check_interval=self.health_check_interval,
            )

            # Create a client that uses the pool
            self.client = ConnectionPoolClient(self.pool)
        elif not self.use_pool and not getattr(self, "_actual_client", None):
            # Create the client directly
            sdk_kwargs = self._build_sdk_kwargs()
            self._actual_client = (
                surrealdb.AsyncSurreal(self.url, **sdk_kwargs)
                if sdk_kwargs
                else surrealdb.AsyncSurreal(self.url)
            )
            self.client = AsyncSurrealClientWrapper(self)

            # Sign in / Auth - skip for embedded (auth is not supported)
            if not _is_embedded_url(self.url):
                if self.token and "auth" not in sdk_kwargs:
                    await self._actual_client.authenticate(self.token)
                elif (
                    self.username
                    and self.password
                    and "auth" not in sdk_kwargs
                ):
                    await self._actual_client.signin(
                        {"username": self.username, "password": self.password}
                    )

            # Use namespace and database
            if self.namespace and self.database:
                await self._actual_client.use(self.namespace, self.database)

        return self.client

    async def authenticate(self, token: str) -> Any:
        """Authenticate to the database with a token.

        Args:
            token: The token to authenticate with

        Returns:
            The result of the authenticate operation

        Raises:
            RuntimeError: If the client is not connected
        """
        if not self.use_pool and not getattr(self, "_actual_client", None):
            raise RuntimeError("Connection is not established. Call connect() first.")
        elif self.use_pool and not self.client:
            raise RuntimeError("Connection is not established. Call connect() first.")

        self.token = token
        if self.use_pool and self.pool:
            self.pool.token = token

        if not self.use_pool and self._actual_client:
            return await self._actual_client.authenticate(token)
        return await self.client.authenticate(token)

    async def disconnect(self) -> None:
        """Disconnect from the database.

        This method closes the client connection if one exists. If use_pool is True,
        it closes the connection pool.
        """
        if self.use_pool and getattr(self, "pool", None):
            await self.pool.close()
            self.pool = None
            self.client = None
        elif not self.use_pool:
            if getattr(self, "_actual_client", None):
                try:
                    await self._actual_client.close()
                except Exception:
                    pass
                self._actual_client = None
            # Leave self.client intact as the AsyncSurrealClientWrapper to intercept subsequent calls

    # Alias for convenience
    close = disconnect

    async def query(
        self, sql: str, vars: Optional[dict] = None
    ) -> Any:
        """Execute a SurrealQL query on this connection.

        Args:
            sql: The SurrealQL query string
            vars: Optional bind variables

        Returns:
            Query result from the server

        """
        if vars is not None:
            from .document import serialize_http_safe

            vars = serialize_http_safe(vars)
            return await self.client.query(sql, vars)
        return await self.client.query(sql)

    async def run_in_transaction(self, coroutines: list) -> list:
        """Execute multiple operations in a transaction.

        This method executes a list of coroutines within a transaction context.

        When using a connection pool, this method **pins a single connection** to the current
        asyncio task for the duration of the transaction. This ensures that all operations
        within the loop use the same underlying physical connection, guaranteeing ACUITY/atomicity.

        Warning:
            - Do not manually commit or cancel transactions within the coroutines.
            - All operations must await; mixing sync/async inside may have unexpected results if not careful.

        Args:
            coroutines: List of coroutines to execute in the transaction

        Returns:
            List of results from the executed coroutines (in order)

        Raises:
            Exception: If any operation in the transaction fails, the transaction is rolled back (CANCEL TRANSACTION).

        """
        # Connection pinning context if using pool
        pinned_connection = None
        token = None

        if self.use_pool:
            pinned_connection = await self.pool.get_connection()
            token = _current_transaction_connection.set(pinned_connection)

        try:
            with _maybe_span(
                "surreal.transaction",
                {
                    "db.system": "surrealdb",
                    "db.name": self.database,
                    "db.namespace": self.namespace,
                    "db.operation": "transaction",
                },
            ):
                await self.client.query("BEGIN TRANSACTION; RETURN 1;")
                try:
                    results = []
                    for coro in coroutines:
                        result = await coro
                        results.append(result)
                    await self.client.query("COMMIT TRANSACTION; RETURN 1;")
                    return results
                except Exception as e:
                    logger.error(f"Transaction failed: {e}", exc_info=True)
                    try:
                        await self.client.query("CANCEL TRANSACTION; RETURN 1;")
                    except Exception:
                        pass
                    raise e
        finally:
            if token:
                _current_transaction_connection.reset(token)
            if pinned_connection:
                await self.pool.return_connection(pinned_connection)

    async def transaction(self, coroutines: list) -> list:
        """Deprecated alias for run_in_transaction()."""
        import warnings
        warnings.warn(
            "conn.transaction() is deprecated, use conn.run_in_transaction() instead. "
            "For the write-behind context manager, use `transaction(conn)` from surrealengine.",
            DeprecationWarning,
            stacklevel=2,
        )
        return await self.run_in_transaction(coroutines)

    async def show_changes(
        self,
        table: str,
        since: Union[int, str, datetime.datetime],
        limit: Optional[int] = None,
    ) -> Any:
        """Replay changefeed events using `SHOW CHANGES FOR TABLE`.

        Args:
            table: Table name with changefeed enabled.
            since: Versionstamp number or datetime expression.
            limit: Optional max number of change entries to return.
        """
        table_name = _validate_changefeed_table_name(table)

        since_sql = _format_changefeed_since_value(since)
        query = f"SHOW CHANGES FOR TABLE {table_name} SINCE {since_sql}"
        if limit is not None:
            if not isinstance(limit, int) or limit <= 0:
                raise ValueError("limit must be a positive integer")
            query += f" LIMIT {limit}"
        query += ";"
        return await self.client.query(query)

    async def clone(
        self, use_pool: bool = False, **kwargs
    ) -> "SurrealEngineAsyncConnection":
        """Create a new unmanaged clone of this connection.

        This spawns a fresh `SurrealEngineAsyncConnection` instance with identical
        server URL, credentials, namespace, and database settings. It bypasses
        the global registry (i.e., not named) so that the connection is entirely
        isolated. Useful for cases that require dedicated WebSockets like LIVE queries.

        Args:
            use_pool: Whether the new cloned connection should use its own pool
            **kwargs: Any overriding initialization parameters

        Returns:
            A new disconnected `SurrealEngineAsyncConnection` instance.
            You must await `.connect()` on the result before using it.
        """
        params = {
            "url": self.url,
            "namespace": self.namespace,
            "database": self.database,
            "username": self.username,
            "password": self.password,
            "token": self.token,
            "async_mode": True,
            "use_pool": use_pool,
            "name": None,  # Explicitly unregistered
            "make_default": False,
            "register_unnamed_default": False,
            "reconnect": self.reconnect,
            "auth": self.auth,
            "renew_access": self.renew_access,
            "streaming": self.streaming,
            "version_check": self.version_check,
            "ping_interval": self.ping_interval,
            "ping_timeout": self.ping_timeout,
            "sdk_timeout": self.sdk_timeout,
        }
        params.update(kwargs)
        # Using factory function logic directly to avoid circular import if needed
        return create_connection(**params)  # type: ignore


def create_connection(
    url: Optional[str] = None,
    namespace: Optional[str] = None,
    database: Optional[str] = None,
    username: Optional[str] = None,
    password: Optional[str] = None,
    token: Optional[str] = None,
    name: Optional[str] = None,
    make_default: bool = False,
    async_mode: bool = True,
    use_pool: bool = False,
    pool_size: int = 10,
    max_idle_time: int = 60,
    connect_timeout: int = 30,
    operation_timeout: int = 30,
    retry_limit: int = 3,
    retry_delay: float = 1.0,
    retry_backoff: float = 2.0,
    validate_on_borrow: bool = True,
    auto_connect: bool = False,
    health_check_interval: int = 30,
    register_unnamed_default: bool = True,
    reconnect: Optional[Any] = None,
    auth: Optional[Any] = None,
    renew_access: Optional[bool] = None,
    streaming: Optional[bool] = None,
    version_check: Optional[bool] = None,
    ping_interval: Optional[float] = None,
    ping_timeout: Optional[float] = None,
    sdk_timeout: Optional[float] = None,
) -> Union["SurrealEngineAsyncConnection", "SurrealEngineSyncConnection"]:
    """Factory function to create a connection of the appropriate type.

    Args:
        url: The URL of the SurrealDB server
        namespace: The namespace to use
        database: The database to use
        username: The username for authentication
        password: The password for authentication
        name: The name to register this connection under in the registry
        make_default: Whether to set this connection as the default
        async_mode: Whether to create an async or sync connection
        use_pool: Whether to use a connection pool (async_mode only)
        pool_size: The size of the connection pool
        max_idle_time: Maximum time in seconds a connection can be idle before being closed
        connect_timeout: Timeout in seconds for establishing a connection
        operation_timeout: Timeout in seconds for operations
        retry_limit: Maximum number of retries for failed operations
        retry_delay: Initial delay in seconds between retries
        retry_backoff: Backoff multiplier for retry delay
        validate_on_borrow: Whether to validate connections when borrowing from the pool
        auto_connect: Whether to automatically connect the connection
        health_check_interval: Background health check interval (seconds) for pools

    Returns:
        A connection of the requested type

    Examples:
        Basic async connection:

        >>> connection = create_connection(
        ...     url="ws://localhost:8001/rpc",
        ...     namespace="test_ns",
        ...     database="test_db",
        ...     username="root",
        ...     password="root",
        ...     make_default=True
        ... )
        >>> # await connection.connect()  # in async context

        Sync connection:

        >>> connection = create_connection(
        ...     url="ws://localhost:8001/rpc",
        ...     namespace="test_ns",
        ...     database="test_db",
        ...     username="root",
        ...     password="root",
        ...     async_mode=False,
        ...     make_default=True
        ... )
        >>> connection.connect()

        Connection with pooling:

        >>> connection = create_connection(
        ...     url="ws://localhost:8000/rpc",
        ...     namespace="production",
        ...     database="app_db",
        ...     username="app_user",
        ...     password="secure_password",
        ...     use_pool=True,
        ...     pool_size=20,
        ...     make_default=True
        ... )

        Named connection with context manager:

        >>> connection = create_connection(
        ...     url="ws://db:8000/rpc",
        ...     namespace="test_ns",
        ...     database="test_db",
        ...     username="root",
        ...     password="root",
        ...     name="test_connection"
        ... )
        >>> # async with connection:  # in async context
        ... #     # Use connection
        ... #     pass

    """
    # Parse connection string if url looks like a full connection URI
    if url and "://" in url and namespace is None and database is None:
        try:
            parsed = parse_connection_string(url)
            namespace = parsed.get("namespace") or namespace
            database = parsed.get("database") or database
            username = parsed.get("username") or username
            password = parsed.get("password") or password
            if not url.startswith(("mem://", "surrealkv://", "file://")):
                url = parsed.get("url") or url
        except Exception:
            pass
    if async_mode:
        connection = SurrealEngineAsyncConnection(
            url=url,
            namespace=namespace,
            database=database,
            username=username,
            password=password,
            token=token,
            name=name,
            make_default=make_default,
            use_pool=use_pool,
            pool_size=pool_size,
            max_idle_time=max_idle_time,
            connect_timeout=connect_timeout,
            operation_timeout=operation_timeout,
            retry_limit=retry_limit,
            retry_delay=retry_delay,
            retry_backoff=retry_backoff,
            validate_on_borrow=validate_on_borrow,
            health_check_interval=health_check_interval,
            register_unnamed_default=register_unnamed_default,
            reconnect=reconnect,
            auth=auth,
            renew_access=renew_access,
            streaming=streaming,
            version_check=version_check,
            ping_interval=ping_interval,
            ping_timeout=ping_timeout,
            sdk_timeout=sdk_timeout,
        )

        # Auto-connect if requested
        if auto_connect:
            raise RuntimeError(
                "auto_connect=True is not supported for async connections. "
                "Use `await connection.connect()` explicitly, or use "
                "`async with connection:` as a context manager."
            )

        return connection
    else:
        connection = SurrealEngineSyncConnection(
            url=url,
            namespace=namespace,
            database=database,
            username=username,
            password=password,
            token=token,
            name=name,
            make_default=make_default,
            register_unnamed_default=register_unnamed_default,
            reconnect=reconnect,
            auth=auth,
            renew_access=renew_access,
            streaming=streaming,
            version_check=version_check,
            ping_interval=ping_interval,
            ping_timeout=ping_timeout,
            sdk_timeout=sdk_timeout,
        )

        # Auto-connect if requested
        if auto_connect:
            connection.connect()

        return connection


class SurrealEngineSyncConnection:
    """Synchronous connection manager for SurrealDB.

    This class manages the synchronous connection to a SurrealDB database, providing methods
    for connecting, disconnecting, and executing transactions. It also provides
    access to the database through the db property.

    Attributes:
        url: The URL of the SurrealDB server
        namespace: The namespace to use
        database: The database to use
        username: The username for authentication
        password: The password for authentication
        client: The SurrealDB sync client instance

    """

    def __init__(
        self,
        url: Optional[str] = None,
        namespace: Optional[str] = None,
        database: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        token: Optional[str] = None,
        name: Optional[str] = None,
        make_default: bool = False,
        register_unnamed_default: bool = True,
        reconnect: Optional[Any] = None,
        auth: Optional[Any] = None,
        renew_access: Optional[bool] = None,
        streaming: Optional[bool] = None,
        version_check: Optional[bool] = None,
        ping_interval: Optional[float] = None,
        ping_timeout: Optional[float] = None,
        sdk_timeout: Optional[float] = None,
    ) -> None:
        """Initialize a new SurrealEngineSyncConnection.

        Args:
            url: The URL of the SurrealDB server
            namespace: The namespace to use
            database: The database to use
            username: The username for authentication
            password: The password for authentication
            name: The name to register this connection under in the registry
            make_default: Whether to set this connection as the default

        """
        self.url = url
        self.namespace = namespace
        self.database = database
        self.username = username
        self.password = password
        self.token = token
        self.client = None
        self._actual_client = None
        self.reconnect = reconnect
        self.auth = auth
        self.renew_access = renew_access
        self.streaming = streaming
        self.version_check = version_check
        self.ping_interval = ping_interval
        self.ping_timeout = ping_timeout
        self.sdk_timeout = sdk_timeout

        if name:
            ConnectionRegistry.add_sync_connection(name, self)
        if make_default or (
            register_unnamed_default
            and name is None
            and not ConnectionRegistry.has_default_sync_connection()
        ):
            ConnectionRegistry.set_default_sync_connection(self)

    def __enter__(self) -> "SurrealEngineSyncConnection":
        """Enter the sync context manager.

        Returns:
            The connection instance

        """
        self.connect()
        from .context import set_active_context_connection

        self._context_token = set_active_context_connection(self)
        return self

    def __exit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc_val: Optional[BaseException],
        exc_tb: Optional[Any],
    ) -> None:
        """Exit the sync context manager.

        Args:
            exc_type: The exception type, if an exception was raised
            exc_val: The exception value, if an exception was raised
            exc_tb: The exception traceback, if an exception was raised

        """
        from .context import reset_active_context_connection

        if hasattr(self, "_context_token"):
            reset_active_context_connection(self._context_token)
        self.disconnect()

    @property
    def db(self) -> SurrealEngine:
        """Get dynamic table accessor.

        Returns:
            A SurrealEngine instance for accessing tables dynamically

        """
        return SurrealEngine(self)

    def is_async(self) -> bool:
        """Check if the connection is asynchronous.

        Returns:
            False

        """
        return False

    def _build_sdk_kwargs(self) -> Dict[str, Any]:
        """Build keyword arguments for ``surrealdb.Surreal(url, **kwargs)``."""
        sdk_kwargs: Dict[str, Any] = {}
        for attr, kw in (
            ("streaming", "streaming"),
            ("ping_interval", "ping_interval"),
            ("ping_timeout", "ping_timeout"),
            ("sdk_timeout", "timeout"),
            ("version_check", "version_check"),
            ("reconnect", "reconnect"),
            ("auth", "auth"),
            ("renew_access", "renew_access"),
        ):
            val = getattr(self, attr, None)
            if val is not None:
                sdk_kwargs[kw] = val
        return sdk_kwargs

    def timeout(self, seconds: Optional[float]) -> Any:
        """Context manager overriding the per-request timeout on the underlying SDK 3.0.0 client."""
        if getattr(self, "client", None) is not None and hasattr(self.client, "timeout"):
            return self.client.timeout(seconds)
        if getattr(self, "_actual_client", None) is not None and hasattr(
            self._actual_client, "timeout"
        ):
            return self._actual_client.timeout(seconds)
        from contextlib import nullcontext

        return nullcontext()

    def query_stream(
        self, sql: str, vars: Optional[Dict[str, Any]] = None, **kwargs: Any
    ) -> Any:
        """Return the SDK 3.0.0 ``SyncRows`` stream for ``query(sql, vars).rows(**kwargs)``."""
        if getattr(self, "client", None) is not None and hasattr(
            self.client, "query_stream"
        ):
            return self.client.query_stream(sql, vars, **kwargs)
        if vars is not None:
            return self.client.query(sql, vars).rows(**kwargs)
        return self.client.query(sql).rows(**kwargs)

    def connect(self) -> Any:
        """Connect to the database.

        This method creates a new client if one doesn't exist.

        Returns:
            The SurrealDB client instance
        """
        if not getattr(self, "_actual_client", None):
            # Create the client directly
            sdk_kwargs = self._build_sdk_kwargs()
            self._actual_client = (
                surrealdb.Surreal(self.url, **sdk_kwargs)
                if sdk_kwargs
                else surrealdb.Surreal(self.url)
            )
            self.client = SyncSurrealClientWrapper(self)

            # Sign in / Auth - skip for embedded (auth is not supported)
            if not _is_embedded_url(self.url):
                if self.token and "auth" not in sdk_kwargs:
                    self._actual_client.authenticate(self.token)
                elif (
                    self.username
                    and self.password
                    and "auth" not in sdk_kwargs
                ):
                    self._actual_client.signin(
                        {"username": self.username, "password": self.password}
                    )

            # Use namespace and database
            if self.namespace and self.database:
                self._actual_client.use(self.namespace, self.database)

        return self.client

    def disconnect(self) -> None:
        """Disconnect from the database.

        This method closes the client connection if one exists.
        """
        if getattr(self, "_actual_client", None):
            try:
                self._actual_client.close()
            except Exception:
                pass
            self._actual_client = None
            # Leave self.client intact as the SyncSurrealClientWrapper to intercept subsequent calls

    def authenticate(self, token: str) -> Any:
        """Authenticate to the database with a token.

        Args:
            token: The token to authenticate with

        Returns:
            The result of the authenticate operation

        Raises:
            RuntimeError: If the client is not connected
        """
        if not getattr(self, "_actual_client", None):
            raise RuntimeError("Connection is not established. Call connect() first.")
        self.token = token
        return self._actual_client.authenticate(token)

    # Alias for convenience
    close = disconnect

    def query(
        self, sql: str, vars: Optional[dict] = None
    ) -> Any:
        """Execute a SurrealQL query on this connection.

        Args:
            sql: The SurrealQL query string
            vars: Optional bind variables

        Returns:
            Query result from the server

        """
        if vars is not None:
            from .document import serialize_http_safe

            vars = serialize_http_safe(vars)
            return self.client.query(sql, vars)
        return self.client.query(sql)

    def run_in_transaction(self, callables: list) -> list:
        """Execute multiple operations in a transaction.

        This method executes a list of callables within a transaction,
        committing the transaction if all operations succeed or canceling
        it if any operation fails.

        Args:
            callables: List of callables to execute in the transaction

        Returns:
            List of results from the callables

        Raises:
            Exception: If any operation in the transaction fails

        """
        self.client.query("BEGIN TRANSACTION;")
        try:
            results = []
            for func in callables:
                result = func()
                results.append(result)
            self.client.query("COMMIT TRANSACTION;")
            return results
        except Exception as e:
            self.client.query("CANCEL TRANSACTION;")
            raise e

    def transaction(self, callables: list) -> list:
        """Deprecated alias for run_in_transaction()."""
        import warnings
        warnings.warn(
            "conn.transaction() is deprecated, use conn.run_in_transaction() instead. "
            "For the write-behind context manager, use `transaction_sync(conn)` from surrealengine.",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.run_in_transaction(callables)

    def show_changes(
        self,
        table: str,
        since: Union[int, str, datetime.datetime],
        limit: Optional[int] = None,
    ) -> Any:
        """Replay changefeed events using `SHOW CHANGES FOR TABLE`."""
        table_name = _validate_changefeed_table_name(table)

        since_sql = _format_changefeed_since_value(since)
        query = f"SHOW CHANGES FOR TABLE {table_name} SINCE {since_sql}"
        if limit is not None:
            if not isinstance(limit, int) or limit <= 0:
                raise ValueError("limit must be a positive integer")
            query += f" LIMIT {limit}"
        query += ";"
        return self.client.query(query)

    def clone(self, **kwargs) -> "SurrealEngineSyncConnection":
        """Create a new unmanaged clone of this synchronous connection.

        Args:
            **kwargs: Any overriding initialization parameters

        Returns:
            A new disconnected `SurrealEngineSyncConnection` instance.
            You must call `.connect()` on the result before using it.
        """
        params = {
            "url": self.url,
            "namespace": self.namespace,
            "database": self.database,
            "username": self.username,
            "password": self.password,
            "token": self.token,
            "async_mode": False,
            "name": None,  # Explicitly unregistered
            "make_default": False,
            "register_unnamed_default": False,
            "reconnect": self.reconnect,
            "auth": self.auth,
            "renew_access": self.renew_access,
            "streaming": self.streaming,
            "version_check": self.version_check,
            "ping_interval": self.ping_interval,
            "ping_timeout": self.ping_timeout,
            "sdk_timeout": self.sdk_timeout,
        }
        params.update(kwargs)
        return create_connection(**params)  # type: ignore
