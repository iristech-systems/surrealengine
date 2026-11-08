"""
v2_1_surrealdb_3_0_showcase.py
==============================
End-to-end showcase of SurrealEngine v2.1.0 & SurrealDB 3.0.0 GA features
running against the embedded engine (mem://) in both async and sync modes.

Highlights:
  1. Safe identifier & record-ID escaping (hyphenated/digit-leading IDs)
  2. Colon-containing string filters vs ReferenceField filters
  3. Partial updates (partial_update with expressions and merge modes)
  4. First-class edge helpers & multi-hop graph traversal
  5. Parameterized raw WHERE (.where_raw / .bind), compound .order_by, & HNSW KNN
  6. SCHEMAFULL nested flexible arrays (ListField(DictField()))
  7. Query result streaming (.stream() / .stream_sync() / async for)
  8. SELECT VALUE, FROM ONLY, values_list(..., flat=True), & values()
  9. Buffered transactions with parameterized queries, relate(), & select() guard
"""

import asyncio
from surrealengine import (
    DictField,
    Document,
    Expr,
    IntField,
    ListField,
    ReferenceField,
    RelationDocument,
    StringField,
    TransactionError,
    VectorField,
    create_connection,
    escape_identifier,
    escape_record_id_str,
    transaction,
    transaction_sync,
)


class Organization(Document):
    name = StringField(required=True)
    external_urn = StringField()

    class Meta:
        collection = "org-unit"


class Panel(Document):
    title = StringField(required=True)
    org = ReferenceField(Organization)
    status_code = StringField(default="urn:status:draft")
    priority = IntField(default=0)
    questions = ListField(field_type=DictField())
    embedding = VectorField(dimension=4, dtype="F32")

    class Meta:
        collection = "panel-item"
        indexes = [
            {
                "name": "idx_panel_embedding",
                "fields": ["embedding"],
                "vector": {"dimension": 4, "distance": "COSINE"},
            }
        ]


class LinkedTo(RelationDocument):
    weight = IntField(default=1)

    class Meta:
        collection = "linked-to"


async def run_async_showcase() -> None:
    print("=== 1. Async Showcase (mem://) ===")
    conn = create_connection(
        "mem://",
        namespace="showcase_ns",
        database="showcase_async",
        async_mode=True,
        make_default=True,
        # SDK 3.0.0 options are accepted uniformly across all schemes
        # (no-op on embedded mem://, active on ws:// / http://)
        sdk_timeout=30.0,
        reconnect=True,
    )
    await conn.connect()
    try:
        # 1. SCHEMAFULL DDL with ListField(DictField()) and hyphenated table names
        await Organization.create_table(conn, schemafull=True)
        await Panel.create_table(conn, schemafull=True)

        # 2. Special/hyphenated Record IDs & colon-containing string values
        org = Organization(
            id=f"{escape_identifier('org-unit')}:{escape_identifier('42-hq')}",
            name="Acme HQ",
            external_urn="urn:acme:org:42",
        )
        await org.save(conn)

        p1 = Panel(
            id=escape_record_id_str("panel-item:panel-1"),
            title="Onboarding Survey",
            org=org.id,
            status_code="urn:status:active:v1",
            priority=10,
            questions=[
                {
                    "id": "q1",
                    "prompt": "Role?",
                    "options": [{"key": "eng", "label": "Engineering"}],
                }
            ],
            embedding=[1.0, 0.0, 0.0, 0.0],
        )
        await p1.save(conn)

        p2 = Panel(
            id=escape_record_id_str("panel-item:panel-2"),
            title="Exit Survey",
            org=org.id,
            status_code="urn:status:active:v1",
            priority=20,
            questions=[{"id": "q2", "prompt": "Feedback?", "extra": {"anonymous": True}}],
            embedding=[0.8, 0.2, 0.0, 0.0],
        )
        await p2.save(conn)

        # 3. Colon-safe string filter + ReferenceField filter
        matched = await (
            Panel.objects.using(conn)
            .filter(status_code="urn:status:active:v1", org=org)
            .order_by("-priority", "title")
            .all()
        )
        assert [m.title for m in matched] == ["Exit Survey", "Onboarding Survey"]
        assert matched[1].questions[0]["options"][0]["key"] == "eng"
        print("  [OK] Colon-safe filters, ReferenceField filter, & SCHEMAFULL nested arrays")

        # 4. Partial update (with expressions & merge mode)
        await p1.partial_update(
            conn,
            set_fields={"priority": Expr.raw("priority + $inc", inc=5)},
        )
        await p1.partial_update(
            conn,
            {"status_code": "urn:status:published"},
            mode="merge",
        )
        await p1.refresh(conn)
        assert p1.priority == 15 and p1.status_code == "urn:status:published"
        print("  [OK] partial_update (with Expr & merge modes)")

        # 5. Edge helpers & multi-hop graph traversal
        await LinkedTo.create_relation(p1, p2, weight=7)
        assert await LinkedTo.exists_between(p1, p2, connection=conn) is True
        edge = await LinkedTo.get_between(p1, p2, connection=conn)
        assert edge is not None and edge.weight == 7

        neighbors = await p1.traverse_from(conn).out("linked-to", "panel-item").all()
        assert len(neighbors) == 1 and neighbors[0].title == "Exit Survey"
        print("  [OK] Edge helpers (exists_between, get_between) & traverse_from")

        # 6. where_raw + bind, HNSW KNN with distance projection, & distinct_values
        knn_hits = await (
            Panel.objects.using(conn)
            .where_raw("priority >= $min_p", min_p=10)
            .semantic_search(
                "embedding",
                [1.0, 0.0, 0.0, 0.0],
                k=2,
                ef=32,
                distance_alias="knn_dist",
                order_by_distance=True,
            )
            .all()
        )
        assert len(knn_hits) == 2 and knn_hits[0].title == "Onboarding Survey"

        distinct_statuses = await Panel.objects.using(conn).distinct_values("status_code")
        assert sorted(distinct_statuses) == ["urn:status:active:v1", "urn:status:published"]
        print("  [OK] where_raw + bind, semantic_search (HNSW ef + distance), & distinct_values")

        # 7. Streaming (.stream() / async for) & SELECT VALUE / FROM ONLY / values_list
        streamed = []
        async for doc in Panel.objects.using(conn).order_by("priority", "ASC"):
            streamed.append(doc.title)
        assert streamed == ["Onboarding Survey", "Exit Survey"]

        titles = await (
            Panel.objects.using(conn)
            .order_by("priority", "ASC")
            .values_list("title", flat=True)
        )
        assert titles == ["Onboarding Survey", "Exit Survey"]

        only_panel = await (
            Panel.objects.using(conn).get_many(["panel-1"]).from_only().first()
        )
        assert only_panel is not None and only_panel.title == "Onboarding Survey"
        print("  [OK] QuerySet streaming, SELECT VALUE (values_list), & FROM ONLY")

        # 8. Buffered transaction with parameterized query, relate(), and select() guard
        async with transaction(conn):
            await conn.client.query(
                "UPDATE `panel-item`:`panel-1` SET priority += $bonus",
                {"bonus": 25},
            )
            await conn.client.relate(
                "panel-item:panel-2", "linked-to", "panel-item:panel-1", {"weight": 2}
            )
            try:
                conn.client.select("panel-item:panel-1")
                raise AssertionError("Expected TransactionError on read inside buffered txn")
            except TransactionError:
                pass

        await p1.refresh(conn)
        assert p1.priority == 40
        print("  [OK] Buffered transaction (parameterized batch, relate, & select guard)")
    finally:
        await conn.disconnect()


def run_sync_showcase() -> None:
    print("\n=== 2. Sync Showcase (mem://) ===")
    conn = create_connection(
        "mem://",
        namespace="showcase_ns",
        database="showcase_sync",
        async_mode=False,
        make_default=False,
    )
    conn.connect()
    try:
        Panel.create_table_sync(conn, schemafull=True)
        p = Panel(
            id=escape_record_id_str("panel-item:sync-1"),
            title="Sync Panel",
            status_code="urn:sync:1",
            priority=5,
            questions=[{"id": "sq1", "tags": ["a", "b"]}],
            embedding=[0.0, 1.0, 0.0, 0.0],
        )
        p.save_sync(conn)

        with transaction_sync(conn):
            conn.client.query(
                "UPDATE `panel-item`:`sync-1` SET priority += $step",
                {"step": 15},
            )

        streamed = [
            doc.title for doc in Panel.objects.using(conn).stream_sync()
        ]
        assert streamed == ["Sync Panel"]

        scores = Panel.objects.using(conn).values_list_sync("priority", flat=True)
        assert scores == [20]
        print("  [OK] Sync SCHEMAFULL DDL, buffered transaction, stream_sync, & values_list_sync")
    finally:
        conn.disconnect()


if __name__ == "__main__":
    asyncio.run(run_async_showcase())
    run_sync_showcase()
    print("\nAll v2.1.0 showcase checks passed!")

