"""
Schema management utilities for SurrealEngine.

This module provides utilities for discovering document classes, generating
schema statements, and creating database tables from Python modules. It supports
both synchronous and asynchronous operations for schema management.

Functions:
    get_document_classes: Discover document classes in a module
    create_tables_from_module: Create database tables from document classes
    generate_schema_statements: Generate SQL schema statements
    generate_schema_statements_from_module: Generate schema from a module
"""

import inspect
import importlib
from typing import Any, Dict, List, Optional, Type
from .functions import get_registered_functions


from .document import Document


def get_document_classes(module_name: str) -> List[Type[Document]]:
    """Get all Document classes defined in a module.

    Args:
        module_name: The name of the module to search

    Returns:
        A list of Document classes defined in the module
    """
    module = importlib.import_module(module_name)
    document_classes = []

    for name, obj in inspect.getmembers(module):
        # Check if it's a class and a subclass of Document (but not Document itself)
        if (
            inspect.isclass(obj)
            and issubclass(obj, Document)
            and obj.__module__ == module_name
            and obj != Document
        ):
            document_classes.append(obj)

    return document_classes


async def create_tables_from_module(
    module_name: str, connection: Optional[Any] = None, schemafull: bool = True
) -> None:
    """Create tables for all Document classes in a module asynchronously.

    Args:
        module_name: The name of the module containing Document classes
        connection: Optional connection to use
        schemafull: Whether to create SCHEMAFULL tables (default: True)
    """
    document_classes = get_document_classes(module_name)

    document_classes = get_document_classes(module_name)

    for doc_class in document_classes:
        # Cast to Any to avoid static analysis issues with dynamic attributes and creates_table
        await getattr(doc_class, "create_table")(
            connection=connection, schemafull=schemafull
        )


def create_tables_from_module_sync(
    module_name: str, connection: Optional[Any] = None, schemafull: bool = True
) -> None:
    """Create tables for all Document classes in a module synchronously.

    Args:
        module_name: The name of the module containing Document classes
        connection: Optional connection to use
        schemafull: Whether to create SCHEMAFULL tables (default: True)
    """
    document_classes = get_document_classes(module_name)

    for doc_class in document_classes:
        getattr(doc_class, "create_table_sync")(
            connection=connection, schemafull=schemafull
        )


def generate_schema_statements(
    document_class: Type[Document], schemafull: bool = True
) -> List[str]:
    """Generate SurrealDB schema statements for a Document class.

    This function generates DEFINE TABLE and DEFINE FIELD statements for a Document class
    without executing them. This is useful for generating schema migration scripts.

    Args:
        document_class: The Document class to generate statements for
        schemafull: Whether to generate SCHEMAFULL tables (default: True)

    Returns:
        A list of SurrealDB schema statements
    """
    statements = []

    # Cast to Any for meta access
    doc_cls_any: Any = document_class
    collection_name = doc_cls_any._get_collection_name()

    # Generate DEFINE TABLE statement
    schema_type = "SCHEMAFULL" if schemafull else "SCHEMALESS"
    table_stmt = f"DEFINE TABLE {collection_name} {schema_type}"

    # Add comment if available
    if document_class.__doc__:
        # Clean up docstring and escape single quotes
        doc = document_class.__doc__.strip().replace("'", "''")
        if doc:
            table_stmt += f" COMMENT '{doc}'"

    statements.append(table_stmt + ";")

    # Generate DEFINE EVENT statements
    events = doc_cls_any._meta.get("events", [])
    if events:
        for event in events:
            if hasattr(event, "to_sql"):
                statements.append(event.to_sql(collection_name) + ";")

    # Generate DEFINE FIELD statements if schemafull or if field is marked with define_schema=True
    for field_name, field in doc_cls_any._fields.items():
        # Skip id field as it's handled by SurrealDB
        if field_name == doc_cls_any._meta.get("id_field", "id"):
            continue

        # Only define fields if schemafull or if field is explicitly marked for schema definition
        if schemafull or field.define_schema:
            _generate_field_statements(
                collection_name, field.db_field, field, document_class, statements
            )

    return statements


def _generate_field_statements(
    table: str,
    current_path: str,
    field: Any,
    document_class: Type,
    statements: List[str],
) -> None:
    """Recursively generate DEFINE FIELD statements."""

    # Cast document_class to Any to access _get_field_type_for_surreal
    doc_cls_any: Any = document_class
    # 1. Base Statement
    field_type = doc_cls_any._get_field_type_for_surreal(field)

    # SurrealDB 3.0 syntax for Fields:
    # DEFINE FIELD name ON table TYPE type [COMPUTED expr] ...
    field_stmt = f"DEFINE FIELD {current_path} ON {table} TYPE {field_type}"

    if getattr(field, "computation_expression", None):
        field_stmt += f" COMPUTED {field.computation_expression}"

    # Build constraints
    exprs: List[str] = []
    if field.required:
        exprs.append("$value != NONE")

    try:
        from .fields.scalar import StringField, NumberField
        from .fields.specialized import ChoiceField
        from .fields.additional import OptionField
        from .fields.embedded import EmbeddedField
        from .fields.collection import DictField, ListField, SetField
    except ImportError:
        # Should not happen within the package
        StringField = NumberField = ChoiceField = OptionField = EmbeddedField = DictField = ListField = SetField = None  # type: ignore

    if StringField and isinstance(field, StringField):
        if getattr(field, "min_length", None) is not None:
            # Cast to int to satisfy type checker
            exprs.append(f"string::len($value) >= {int(field.min_length)}")  # type: ignore
        if getattr(field, "max_length", None) is not None:
            exprs.append(f"string::len($value) <= {int(field.max_length)}")  # type: ignore
        if getattr(field, "regex_pattern", None):
            from .surrealql import escape_literal

            pat = field.regex_pattern
            exprs.append(f"string::matches($value, {escape_literal(pat)})")
        if getattr(field, "choices", None):
            vals = []
            for v in field.choices:
                if isinstance(v, str):
                    s = v.replace("\\", r"\\").replace('"', r"\"")
                    vals.append(f'"{s}"')
                else:
                    vals.append(str(v).lower() if isinstance(v, bool) else str(v))
            exprs.append(f"$value IN [{', '.join(vals)}]")

    if NumberField and isinstance(field, NumberField):
        if getattr(field, "min_value", None) is not None:
            exprs.append(f"$value >= {field.min_value}")
        if getattr(field, "max_value", None) is not None:
            exprs.append(f"$value <= {field.max_value}")

    if ChoiceField and isinstance(field, ChoiceField):
        vals = []
        for v in field.values:
            if isinstance(v, str):
                s = v.replace("\\", r"\\").replace('"', r"\"")
                vals.append(f'"{s}"')
            else:
                vals.append(str(v).lower() if isinstance(v, bool) else str(v))
        exprs.append(f"$value IN [{', '.join(vals)}]")

    if getattr(field, "assertion", None):
        exprs.append(field.assertion)

    if exprs:
        field_stmt += " ASSERT " + " AND ".join(exprs)

    # Sets Deduplication (redundant if using native set type in v3.0; the
    # type may be a union like 'none | set<none | string>')
    if getattr(field, "_is_set", False) and not (
        field_type == "set" or "set<" in field_type
    ):
        field_stmt += " VALUE $value.distinct()"
    # Reference
    elif getattr(field, "reference", False):
        if hasattr(field, "get_reference_clause"):
            field_stmt += " " + field.get_reference_clause()
        else:
            field_stmt += " REFERENCE"
    # Default
    elif field.default is not None and not callable(field.default):
        from .surrealql import escape_literal

        field_stmt += f" VALUE {escape_literal(field.default)}"

    # Field comment
    if getattr(field, "comment", None):
        c = field.comment.replace("\\", r"\\").replace('"', r"\"")
        field_stmt += f' COMMENT "{c}"'

    statements.append(field_stmt + ";")

    # 2. Recursively define sub-fields for EmbeddedDocument
    if EmbeddedField and isinstance(field, EmbeddedField):
        embedded_doc_cls = field.document_type
        id_field = getattr(embedded_doc_cls, "_meta", {}).get("id_field", "id")
        if hasattr(embedded_doc_cls, "_fields"):
            for sub_name, sub_field in embedded_doc_cls._fields.items():
                if sub_name == id_field:
                    continue
                sub_path = f"{current_path}.{sub_field.db_field or sub_name}"
                _generate_field_statements(
                    table, sub_path, sub_field, document_class, statements
                )

    # 3. Recursively define keys for DictField if schema is provided
    if DictField and isinstance(field, DictField) and field.schema:
        for key, sub_field in field.schema.items():
            # For DictField, the key is the path element
            sub_path = f"{current_path}.{key}"
            _generate_field_statements(
                table, sub_path, sub_field, document_class, statements
            )

    # 4. Wildcard element definitions for ListField / SetField wrapping DictField or EmbeddedField
    if (
        ListField
        and SetField
        and isinstance(field, (ListField, SetField))
        and getattr(field, "field_type", None) is not None
    ):
        inner = field.field_type
        if OptionField and isinstance(inner, OptionField) and getattr(inner, "field_type", None):
            inner = inner.field_type
        if DictField and isinstance(inner, DictField):
            flex_suffix = " FLEXIBLE" if getattr(inner, "flexible", True) else ""
            statements.append(
                f"DEFINE FIELD OVERWRITE {current_path}.* ON {table} TYPE object{flex_suffix};"
            )
            if getattr(inner, "schema", None):
                for key, sub_field in inner.schema.items():
                    sub_path = f"{current_path}.*.{key}"
                    _generate_field_statements(
                        table, sub_path, sub_field, document_class, statements
                    )
        elif EmbeddedField and isinstance(inner, EmbeddedField):
            flex_suffix = " FLEXIBLE" if getattr(inner, "flexible", False) else ""
            statements.append(
                f"DEFINE FIELD OVERWRITE {current_path}.* ON {table} TYPE object{flex_suffix};"
            )
            embedded_doc_cls = inner.document_type
            id_field = getattr(embedded_doc_cls, "_meta", {}).get("id_field", "id")
            if hasattr(embedded_doc_cls, "_fields"):
                for sub_name, sub_field in embedded_doc_cls._fields.items():
                    if sub_name == id_field:
                        continue
                    sub_path = f"{current_path}.*.{sub_field.db_field or sub_name}"
                    _generate_field_statements(
                        table, sub_path, sub_field, document_class, statements
                    )


def generate_schema_statements_from_module(
    module_name: str, schemafull: bool = True
) -> Dict[str, List[str]]:
    """Generate SurrealDB schema statements for all Document classes in a module.

    Args:
        module_name: The name of the module containing Document classes
        schemafull: Whether to generate SCHEMAFULL tables (default: True)

    Returns:
        A dictionary mapping class names to lists of SurrealDB schema statements
    """
    document_classes = get_document_classes(module_name)
    schema_statements = {}

    for doc_class in document_classes:
        class_name = doc_class.__name__
        statements = generate_schema_statements(doc_class, schemafull=schemafull)
        schema_statements[class_name] = statements

    return schema_statements


def generate_function_statements() -> List[str]:
    """Generate DEFINE FUNCTION statements for all registered functions."""
    statements = []
    for func in get_registered_functions():
        statements.append(func.to_sql())
    return statements
