"""SurrealQL escaping and formatting utilities.

These helpers provide consistent escaping for identifiers and literals in
SurrealQL strings, reducing the risk of malformed queries and injection.

Notes:
- For literals, we prefer json.dumps for strings, numbers, booleans, nulls.
- For SurrealDB RecordIDs (like table:123 or table:slug), we emit them as-is
  without quotes.
- For dicts that represent records with an 'id' key, we pass through the id
  when it looks like a RecordID.
"""
from __future__ import annotations

import json
import re
import datetime
from typing import Any


try:
    from surrealdb import Datetime
except ImportError:
    Datetime = None

# A SurrealDB record id is ``table:id`` where *id* is a bare identifier, a
# number, or a quoted/angle-bracketed string. Since SurrealDB 2.6.0 - and the
# 3.0.1 SDKs that render ``str(RecordID(...))`` with backticks instead of
# ``⟨...⟩`` - the quoted form is delimited with backticks, doubling a backtick
# to escape one. Text written with the older angle brackets is still parsed, so
# both spellings are accepted here.
_record_id_re = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*:(?:`[^`]*`|[a-zA-Z0-9_.\-]+|⟨[a-zA-Z0-9_.\-]+⟩)$"
)


def is_record_id(value: Any) -> bool:
    if isinstance(value, str):
        # Reject URL schemes and whitespace
        if '://' in value or any(ch.isspace() for ch in value):
            return False
        return bool(_record_id_re.match(value))
    try:
        # Some SDKs expose RecordID objects with string repr
        from surrealdb import RecordID  # type: ignore
        return isinstance(value, RecordID)
    except Exception:
        return False


def escape_identifier(name: str) -> str:
    """Escape an identifier (field or table name).

    SurrealQL identifiers are typically safe if they match [A-Za-z_][A-Za-z0-9_]*
    and dotted paths like a.b.c. For safety, we wrap in backticks if it contains
    special characters.

    Since SurrealDB 2.6.0 - and the 3.0.1 SDKs that render record ids with
    backticks instead of angle brackets - delimited identifiers are wrapped in
    backticks, doubling a backtick to escape one. The older angle-bracket
    spelling is still parsed by every supported server, so it remains accepted
    here as an input, but output is backticks.
    """
    if not name:
        # An empty identifier still needs its (empty) delimiter pair.
        return "``"
    inner, was_quoted = _strip_identifier_delimiters(str(name))
    if not was_quoted and _is_bare_identifier(inner):
        return inner
    safe = inner.replace("`", "``")
    return f"`{safe}`"


def _is_bare_identifier(name: str) -> bool:
    """True when *name* is a plain, unquoted SurrealQL identifier."""
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$", name):
        return False
    # A leading digit is not a bare identifier either: the parser has already
    # committed to reading a number by the time it reaches the letters, and a
    # name made only of symbols/underscores is not distinguishable from a
    # numeric id in SurrealQL's record-id literal syntax.
    if name[0].isascii() and name[0].isdigit():
        return False
    if not any(ch.isascii() and ch.isalpha() for ch in name):
        return False
    return True


def _strip_identifier_delimiters(text: str) -> tuple[str, bool]:
    """Strip one outer layer of SurrealQL identifier delimiters (backticks or angle brackets).

    Returns ``(unwrapped_text, was_quoted)``.
    """
    if len(text) >= 2 and text[0] == "`" and text[-1] == "`":
        inner = text[1:-1].replace("``", "`").replace("\\`", "`")
        return inner, True
    if len(text) >= 2 and text[0] == "⟨" and text[-1] == "⟩":
        inner = text[1:-1].replace("\\⟩", "⟩")
        return inner, True
    return text, False


def escape_record_id_part(id_value: Any) -> str:
    """Render a record-id *id* half, bare when it is a plain number.

    A numeric id stays bare (``users:123``); a string id that needs quoting is
    wrapped in backticks, doubling a backtick to escape one. If the input was
    already explicitly delimiter-quoted (e.g. ``RecordID("users", "123")`` ->
    ``⟨123⟩`` or ``` `123` ```), it stays quoted so string-of-digits ids are
    not conflated with integer ids.
    """
    if isinstance(id_value, int) and not isinstance(id_value, bool):
        return str(id_value)
    value = str(id_value)
    inner, was_quoted = _strip_identifier_delimiters(value)
    if not was_quoted and inner.isascii() and inner.isdigit():
        return inner
    return escape_identifier(inner)


def escape_record_id(table: str, id_value: Any) -> str:
    """Render a full SurrealDB record-id target (``table:id``) for SurrealQL.

    The table half is escaped like any identifier and the id half is escaped
    like any identifier unless it is a plain number, so a record such as
    ``users:`john-doe``` renders with backticks while a numeric one stays bare.
    """
    table_inner, _ = _strip_identifier_delimiters(str(table))
    return f"{escape_identifier(table_inner)}:{escape_record_id_part(id_value)}"


def escape_record_id_str(record_id: Any) -> str:
    """Escape a full ``table:id`` record-id string (or ``RecordID``) for SurrealQL.

    Accepts the bare form (``users:123``), angle-bracketed form
    (``users:⟨john-doe⟩``), backticked form (``users:`john-doe```), or a
    ``surrealdb.RecordID`` instance, and returns the target with backtick
    delimiters where quoting is needed.
    """
    try:
        from surrealdb import RecordID  # type: ignore

        if isinstance(record_id, RecordID):
            table_str = escape_identifier(str(record_id.table_name))
            if isinstance(record_id.id, int) and not isinstance(record_id.id, bool):
                return f"{table_str}:{record_id.id}"
            if isinstance(record_id.id, str):
                return f"{table_str}:{escape_identifier(record_id.id)}"
            return f"{table_str}:{escape_record_id_part(record_id.id)}"
    except Exception:
        pass

    value = str(record_id) if record_id is not None else ""
    if not value:
        return value
    if ":" not in value:
        return escape_record_id_part(value)
    table, sep, id_part = value.partition(":")
    if not sep or not table or not id_part:
        return escape_identifier(value)
    table_inner, _ = _strip_identifier_delimiters(table)
    return f"{escape_identifier(table_inner)}:{escape_record_id_part(id_part)}"


def _iso_from_datetime_obj(value: Any) -> str:
    """Extract ISO string from Datetime object or return as-is if string-like."""
    if hasattr(value, 'inner') and isinstance(value.inner, datetime.datetime):
        s = value.inner
    elif hasattr(value, 'dt') and isinstance(value.dt, datetime.datetime):
        s = value.dt
    else:
        # Fallback
        return str(value)
    
    if isinstance(s, datetime.datetime):
        if s.tzinfo is None:
            s = s.replace(tzinfo=datetime.timezone.utc)
        return s.isoformat().replace("+00:00", "Z")
    return str(s)


def escape_literal(value: Any, *, allow_record_id_str: bool = True) -> str:
    """Escape a literal value for SurrealQL.

    Handles:
    - Strings/numbers/bools/null via json.dumps (with Surreal datetime literal passthrough)
    - RecordIDs as-unquoted (when ``allow_record_id_str=True`` or value is a ``RecordID`` instance)
    - datetime and IsoDateTimeWrapper -> Surreal literal d'...Z'
    - lists/tuples/sets -> recurse
    - dicts: if has 'id' that is a record id, use that; else serialize as map with escaped values
    - Expr: render raw
    """
    # Avoid import cycle: compare by name to tolerate optional import
    try:
        from .expr import Expr  # type: ignore
        if isinstance(value, Expr):
            return str(value)
    except Exception:
        # If Expr cannot be imported here, fall through
        pass

    try:
        from surrealdb import RecordID  # type: ignore

        if isinstance(value, RecordID):
            return escape_record_id_str(value)
    except Exception:
        pass

    # Document-like object with .id and _data
    if (
        hasattr(value, "id")
        and hasattr(value, "_data")
        and not isinstance(value, (str, bytes, dict))
    ):
        doc_id = getattr(value, "id", None)
        if doc_id:
            return escape_record_id_str(doc_id)

    # RecordID string (only when allow_record_id_str=True)
    if allow_record_id_str and isinstance(value, str) and is_record_id(value):
        return escape_record_id_str(value)

    # Datetime wrapper
    if Datetime is not None and isinstance(value, Datetime):
        iso = _iso_from_datetime_obj(value)
        # Check if already has d' prefix (unlikely for ISO extract but possible if str fallback)
        if iso.startswith("d'") and iso.endswith("'"):
            return iso
        return f"d'{iso}'"

    # Python datetime
    if isinstance(value, datetime.datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=datetime.timezone.utc)
        iso = dt.isoformat().replace("+00:00", "Z")
        return f"d'{iso}'"

    # Strings: pass Surreal datetime literal through unchanged
    if isinstance(value, str):
        s = value.strip()
        if s.startswith("d'") and s.endswith("'"):
            inner = s[2:-1]
            # Ensure no unescaped quotes inside the literal to prevent SQL injection
            if "'" not in inner:
                return s
        return json.dumps(value)

    # dict with 'id' that is a record id
    if (
        allow_record_id_str
        and isinstance(value, dict)
        and "id" in value
        and is_record_id(value["id"])
    ):
        return escape_record_id_str(value["id"])

    # collections -> preserve record ids and dt literals
    if isinstance(value, (list, tuple, set)):
        parts = [
            escape_literal(v, allow_record_id_str=allow_record_id_str) for v in value
        ]
        return f"[{', '.join(parts)}]"

    # General dict: escape each value
    if isinstance(value, dict):
        items = []
        for k, v in value.items():
            items.append(
                json.dumps(str(k))
                + ": "
                + escape_literal(v, allow_record_id_str=allow_record_id_str)
            )
        return "{" + ", ".join(items) + "}"

    # Fallback: JSON
    try:
        from surrealdb import Null
        if value is Null:
            return "null"
    except ImportError:
        pass
    return json.dumps(value)


def resolve_record_target(
    record_target: Any,
    table: str | None = None,
    *,
    table_name: str | None = None,
) -> str:
    """Resolve and escape a record target (Document, RecordID, 'table:id', or bare id).

    Args:
        record_target: Document instance, ``surrealdb.RecordID``, dict with ``'id'``,
            ``'table:id'`` string, or bare record ID.
        table: Optional table/collection name used when ``record_target`` is a bare ID.
        table_name: Alias for ``table``.

    Returns:
        Safe SurrealQL record target literal (e.g. ``users:`john-doe``` or ``users:123``).
    """
    if table is None and table_name is not None:
        table = table_name
    if record_target is None:
        raise ValueError("record_target cannot be None")

    # Document-like object with .id attribute (but not RecordID, which also has .id)
    try:
        from surrealdb import RecordID  # type: ignore
    except Exception:
        RecordID = None  # type: ignore

    if RecordID is not None and isinstance(record_target, RecordID):
        return escape_record_id_str(record_target)

    if isinstance(record_target, dict) and "id" in record_target:
        record_target = record_target["id"]
    elif hasattr(record_target, "id") and not isinstance(record_target, (str, bytes)):
        if table is None and hasattr(record_target, "_get_collection_name"):
            try:
                table = record_target._get_collection_name()
            except Exception:
                pass
        record_target = getattr(record_target, "id")

    if RecordID is not None and isinstance(record_target, RecordID):
        return escape_record_id_str(record_target)

    if record_target is None or (isinstance(record_target, str) and not record_target.strip()):
        raise ValueError("record_target has no valid ID")

    if isinstance(record_target, int) and not isinstance(record_target, bool):
        if table:
            return escape_record_id(table, record_target)
        return str(record_target)

    text = str(record_target).strip()
    if ":" in text:
        return escape_record_id_str(text)
    if table:
        return escape_record_id(table, text)
    return escape_record_id_str(text)


def build_partial_update_statement(
    record_target: Any,
    values: Any = None,
    *,
    table: str | None = None,
    table_name: str | None = None,
    mode: str = "set",
    returning: str | None = "after",
    param_prefix: str = "_upd",
) -> tuple[str, dict[str, Any]]:
    """Build a parameterized SurrealQL ``UPDATE <record_target>`` statement.

    Args:
        record_target: Document instance, ``RecordID``, ``'table:id'``, or bare id.
        values: Dict of field updates (for ``mode='set'|'merge'|'content'``) or
            list of JSON Patch operations (for ``mode='patch'``).
        table: Optional table name when ``record_target`` is a bare ID.
        table_name: Alias for ``table``.
        mode: One of ``'set'``, ``'merge'``, ``'content'``, or ``'patch'``.
        returning: Optional return clause: ``'after'``, ``'before'``, ``'diff'``,
            ``'none'``, or ``None``.
        param_prefix: Prefix for bound query parameter names.

    Returns:
        Tuple of ``(sql_statement, query_params)``.
    """
    if table is None and table_name is not None:
        table = table_name
    escaped_rid = resolve_record_target(record_target, table=table)
    normalized_mode = (mode or "set").strip().lower()
    params: dict[str, Any] = {}

    try:
        from .expr import Expr  # type: ignore
    except Exception:
        Expr = None  # type: ignore

    if normalized_mode == "set":
        if not isinstance(values, dict) or not values:
            raise ValueError("build_partial_update_statement(mode='set') requires a non-empty dict of values")
        assignments: list[str] = []
        for idx, (field_name, field_val) in enumerate(values.items()):
            safe_field = escape_identifier(str(field_name))
            if Expr is not None and isinstance(field_val, Expr):
                assignments.append(f"{safe_field} = {field_val}")
                if hasattr(field_val, "params") and field_val.params:
                    params.update(field_val.params)
            else:
                param_name = f"{param_prefix}_{idx}"
                params[param_name] = field_val
                assignments.append(f"{safe_field} = ${param_name}")
        sql = f"UPDATE {escaped_rid} SET {', '.join(assignments)}"
    elif normalized_mode == "merge":
        if not isinstance(values, dict):
            raise ValueError("build_partial_update_statement(mode='merge') requires a dict of values")
        param_name = f"{param_prefix}_data"
        params[param_name] = values
        sql = f"UPDATE {escaped_rid} MERGE ${param_name}"
    elif normalized_mode == "content":
        if not isinstance(values, dict):
            raise ValueError("build_partial_update_statement(mode='content') requires a dict of values")
        param_name = f"{param_prefix}_data"
        params[param_name] = values
        sql = f"UPDATE {escaped_rid} CONTENT ${param_name}"
    elif normalized_mode == "patch":
        if not isinstance(values, (list, tuple)):
            raise ValueError("build_partial_update_statement(mode='patch') requires a list of patch operations")
        param_name = f"{param_prefix}_ops"
        params[param_name] = list(values)
        sql = f"UPDATE {escaped_rid} PATCH ${param_name}"
    else:
        raise ValueError(
            f"Unsupported partial update mode '{mode}'. Choose from: 'set', 'merge', 'content', 'patch'."
        )

    if returning is not None:
        ret_upper = str(returning).strip().upper()
        if ret_upper in ("BEFORE", "AFTER", "DIFF", "NONE"):
            sql += f" RETURN {ret_upper}"

    return sql, params


_ARROW_TOKEN_RE = re.compile(r"(<->|->|<-)")


def _normalize_arrow_direction(direction: str) -> str:
    d = str(direction or "out").strip().lower()
    if d in ("->", "out", "outbound", "forward"):
        return "->"
    if d in ("<-", "in", "inbound", "reverse", "backward"):
        return "<-"
    if d in ("<->", "both", "bidirectional", "any"):
        return "<->"
    raise ValueError(
        f"Invalid traversal direction '{direction}'. Expected 'out'/'->', 'in'/'<-', or 'both'/'<->'."
    )


def _format_traversal_token(token: str) -> str:
    t = token.strip()
    if not t or t in ("?", "*"):
        return t or "?"
    if t.endswith(".*"):
        prefix = t[:-2]
        if prefix in ("?", "*"):
            return t
        inner, _ = _strip_identifier_delimiters(prefix)
        return f"{escape_identifier(inner)}.*"
    # Preserve inline filter or destructure expressions such as (edge WHERE ...) or {id, name}
    if any(ch in t for ch in ("(", ")", "[", "]", "{", "}", " ", ":")):
        return t
    inner, _ = _strip_identifier_delimiters(t)
    return escape_identifier(inner)


def format_traversal_path(
    *hops: Any,
    direction: str = "out",
    target: Any = None,
) -> str:
    """Format a single- or multi-hop SurrealQL arrow traversal path safely.

    Accepts:
    - Raw arrow path strings such as ``"->knows->users"``, ``"->has-edge->?"``,
      ``"<-parent_of<-?"``, or ``"<->peer_of<->?"`` (escaping non-wildcard identifiers).
    - Plain edge names or model classes such as ``format_traversal_path("knows")``
      (renders ``"->knows->?"``) or ``format_traversal_path("knows", "works_at")``
      (renders ``"->knows->?->works_at->?"``).
    - Tuple hop specs ``(direction, edge)`` or ``(direction, edge, target_table)``, e.g.
      ``format_traversal_path(("out", "authored", "articles"), ("in", "cited_by"))``.
    """
    default_arrow = _normalize_arrow_direction(direction)
    if len(hops) == 1 and isinstance(hops[0], (list, tuple)) and hops[0] and not (
        len(hops[0]) in (2, 3)
        and isinstance(hops[0][0], str)
        and hops[0][0].strip().lower()
        in ("->", "<-", "<->", "out", "in", "both", "outbound", "inbound", "bidirectional")
    ):
        hops = tuple(hops[0])

    parts: list[str] = []
    for hop in hops:
        if hop is None:
            parts.append(f"{default_arrow}?")
            continue
        if hasattr(hop, "_get_collection_name"):
            col_name = hop._get_collection_name()
            parts.append(f"{default_arrow}{escape_identifier(str(col_name))}")
            continue
        if isinstance(hop, (tuple, list)):
            if len(hop) == 2:
                hop_dir, step_spec = hop
                arrow = _normalize_arrow_direction(hop_dir)
                step_name = (
                    step_spec._get_collection_name()
                    if hasattr(step_spec, "_get_collection_name")
                    else ("?" if step_spec is None else str(step_spec))
                )
                parts.append(f"{arrow}{_format_traversal_token(step_name)}")
            elif len(hop) == 3:
                hop_dir, edge_spec, hop_target = hop
                arrow = _normalize_arrow_direction(hop_dir)
                edge_name = (
                    edge_spec._get_collection_name()
                    if hasattr(edge_spec, "_get_collection_name")
                    else ("?" if edge_spec is None else str(edge_spec))
                )
                target_name = (
                    hop_target._get_collection_name()
                    if hasattr(hop_target, "_get_collection_name")
                    else ("?" if hop_target is None else str(hop_target))
                )
                parts.append(
                    f"{arrow}{_format_traversal_token(edge_name)}{arrow}{_format_traversal_token(target_name)}"
                )
            else:
                raise ValueError(
                    "Traversal hop tuple must be (direction, step) or (direction, edge, target)"
                )
            continue

        hop_str = str(hop).strip()
        if not hop_str:
            continue
        if "->" in hop_str or "<-" in hop_str:
            tokens = _ARROW_TOKEN_RE.split(hop_str)
            rebuilt: list[str] = []
            for tok in tokens:
                if not tok:
                    continue
                if tok in ("<->", "->", "<-"):
                    rebuilt.append(tok)
                else:
                    rebuilt.append(_format_traversal_token(tok))
            rendered_hop = "".join(rebuilt)
            if not rendered_hop.startswith(("->", "<-", "<->")):
                rendered_hop = f"{default_arrow}{rendered_hop}"
            parts.append(rendered_hop)
        else:
            parts.append(f"{default_arrow}{_format_traversal_token(hop_str)}")

    if target is not None:
        t_name = (
            target._get_collection_name()
            if hasattr(target, "_get_collection_name")
            else str(target)
        )
        parts.append(f"{default_arrow}{_format_traversal_token(t_name)}")

    return "".join(parts)

