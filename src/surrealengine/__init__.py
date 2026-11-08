"""SurrealEngine: Object-Document Mapper for SurrealDB with both sync and async support.

SurrealEngine is a comprehensive Object-Document Mapper (ODM) for SurrealDB that provides
an intuitive Python interface for database operations. It supports both synchronous and
asynchronous operations, connection pooling, field validation, query building, and
graph-based relationships.

Key Features:
    - Dual sync/async support for all operations
    - Connection pooling and management
    - Rich field types with validation
    - Query builder with Django-style filtering
    - Graph relationships and traversal
    - Materialized views and aggregations
    - Schema management and migrations
    - Signals for model lifecycle events

Example:
    Basic document definition and usage:

    >>> from surrealengine import Document, StringField, IntField
    >>> from surrealengine import create_connection
    >>>
    >>> class User(Document):
    ...     name = StringField(required=True)
    ...     age = IntField()
    ...
    ...     class Meta:
    ...         collection = "users"
    >>>
    >>> # Create connection and save user
    >>> connection = create_connection("ws://localhost:8000/rpc")
    >>> # await connection.connect()  # in async context
    >>>
    >>> user = User(name="Alice", age=30)
    >>> # await user.save()  # in async context
    >>> print(f"Created user: {user.id}")

Modules:
    connection: Database connection management and pooling
    document: Core document classes and metaclasses
    fields: Field types for document schemas
    query: Query building and execution
    exceptions: Custom exception classes
    schema: Schema management utilities
    signals: Model lifecycle signals
    materialized_view: Materialized view support
    aggregation: Data aggregation utilities
"""

from .connection import (
    SurrealEngineAsyncConnection,
    SurrealEngineSyncConnection,
    ConnectionRegistry,
    create_connection,
    parse_connection_string,
    BaseSurrealEngineConnection,
)
from .raw_connection import RawSurrealConnection


from .schemaless import SurrealEngine
from .document import Document, RelationDocument, RelationshipAccessor
from .signals import receiver
from .exceptions import (
    DoesNotExist,
    MultipleObjectsReturned,
    ValidationError,
    DocumentNotSavedError,
    TransactionError,
)
from .fields import (
    BooleanField,
    DateTimeField,
    DictField,
    Field,
    FloatField,
    GeometryField,
    IntField,
    ListField,
    NumberField,
    ReferenceField,
    RelationField,
    StringField,
    FutureField,
    DecimalField,
    DurationField,
    OptionField,
    LiteralField,
    RangeField,
    SetField,
    TimeSeriesField,
    EmailField,
    URLField,
    IPAddressField,
    SlugField,
    ChoiceField,
    EmbeddedField,
    RecordIDField,
    VectorField,
    IncomingReferenceField,
    ComputedField,
    SequenceField,
    PointField,
    BytesField,
    RegexField,
    UUIDField,
    TableField,
)
from .embedded import EmbeddedDocument
from .materialized_view import (
    MaterializedView,
    Aggregation,
    Count,
    Mean,
    Sum,
    Min,
    Max,
    ArrayCollect,
    Median,
    StdDev,
    Variance,
    Percentile,
    Distinct,
    GroupConcat,
    CountIf,
    SumIf,
    MeanIf,
    MinIf,
    MaxIf,
    DistinctCountIf,
)
from .meta import DocumentMetaOptions
from .query import QuerySet, RelationQuerySet
from .query_expressions import Q, QueryExpression
from .aggregation import AggregationPipeline
from .expr import Expr
from .surrealql import (
    build_partial_update_statement,
    escape_identifier,
    escape_literal,
    escape_record_id,
    escape_record_id_part,
    escape_record_id_str,
    format_traversal_path,
    resolve_record_target,
)
from .record_id_utils import RecordIdUtils
from surrealdb import RecordID
from .schema import (
    get_document_classes,
    create_tables_from_module,
    create_tables_from_module_sync,
    generate_schema_statements,
    generate_schema_statements_from_module,
)
from .datagrid_api import (
    DataGridQueryBuilder,
    get_grid_data,
    get_grid_data_sync,
    parse_datatables_params,
    format_datatables_response,
)
from .context import (
    using_connection,
    get_active_connection,
    using_sync_manager,
    get_active_sync_manager,
)
from .reactive import ReactiveQuerySet
from .events import LiveEvent, Event
from .functions import surreal_func, SurrealFunction
from .relation_update import patch_relation_document
from .table import Table, FieldDef, IndexDef
from .transaction import (
    transaction,
    transaction_sync,
    transactional,
    transactional_sync,
    supports_native_transactions,
)
from .mixins import TimestampMixin, SoftDeleteMixin
from .sync_manager import (
    SyncManager,
    SyncConfig,
    SyncStatus,
    SyncPolicy,
    SyncMode,
    FreshnessMode,
    BackpressurePolicy,
    LiveSubscription,
    create_sync_manager,
)

# For backward compatibility
SurrealEngineConnection = SurrealEngineAsyncConnection

__version__ = "2.1.0"
__all__ = [
    "SurrealEngine",
    "SurrealEngineAsyncConnection",
    "SurrealEngineSyncConnection",
    "SurrealEngineConnection",  # For backward compatibility
    "BaseSurrealEngineConnection",
    "create_connection",
    "ConnectionRegistry",
    "RawSurrealConnection",
    "Document",
    "DocumentMetaOptions",
    "RelationDocument",
    "RelationshipAccessor",
    "receiver",
    "DoesNotExist",
    "MultipleObjectsReturned",
    "ValidationError",
    "TransactionError",
    "EmbeddedDocument",
    "Field",
    "EmbeddedField",
    "StringField",
    "NumberField",
    "IntField",
    "FloatField",
    "BooleanField",
    "DateTimeField",
    "ListField",
    "DictField",
    "ReferenceField",
    "RelationField",
    "GeometryField",
    "QuerySet",
    "RelationQuerySet",
    "Q",
    "QueryExpression",
    "Expr",
    "RecordIdUtils",
    "DurationField",
    "OptionField",
    "FutureField",
    "DecimalField",
    "LiteralField",
    "RangeField",
    "SetField",
    "TimeSeriesField",
    "EmailField",
    "URLField",
    "IPAddressField",
    "SlugField",
    "ChoiceField",
    "MaterializedView",
    # Aggregation classes
    "AggregationPipeline",
    "Aggregation",
    "Count",
    "Mean",
    "Sum",
    "Min",
    "Max",
    "ArrayCollect",
    "Median",
    "StdDev",
    "Variance",
    "Percentile",
    "Distinct",
    "GroupConcat",
    "CountIf",
    "SumIf",
    "MeanIf",
    "MinIf",
    "MaxIf",
    "DistinctCountIf",
    # Schema generation functions
    "get_document_classes",
    "create_tables_from_module",
    "create_tables_from_module_sync",
    "generate_schema_statements",
    "generate_schema_statements_from_module",
    # DataGrid helpers
    "DataGridQueryBuilder",
    "get_grid_data",
    "get_grid_data_sync",
    "parse_datatables_params",
    "format_datatables_response",
    # SurrealQL helpers
    "build_partial_update_statement",
    "escape_identifier",
    "escape_literal",
    "escape_record_id",
    "escape_record_id_part",
    "escape_record_id_str",
    "format_traversal_path",
    "resolve_record_target",
    # Context management
    "using_connection",
    "get_active_connection",
    "using_sync_manager",
    "get_active_sync_manager",
    "ReactiveQuerySet",
    "SyncManager",
    "SyncConfig",
    "SyncStatus",
    "SyncPolicy",
    "SyncMode",
    "FreshnessMode",
    "BackpressurePolicy",
    "LiveSubscription",
    "create_sync_manager",
    "LiveEvent",
    "Event",
    "surreal_func",
    "SurrealFunction",
    "RecordIDField",
    "RecordID",
    "VectorField",
    "IncomingReferenceField",
    "ComputedField",
    "SequenceField",
    "PointField",
    "BytesField",
    "RegexField",
    "UUIDField",
    "TableField",
    "TimestampMixin",
    "SoftDeleteMixin",
    "parse_connection_string",
    "Table",
    "FieldDef",
    "IndexDef",
    # Transactions
    "transaction",
    "transaction_sync",
    "transactional",
    "transactional_sync",
    "supports_native_transactions",
]

# Apply the patch to add update methods to RelationDocument
patch_relation_document()
