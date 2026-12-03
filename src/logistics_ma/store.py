"""Operational record store.

PostgreSQL is the authoritative database in deployment. The same schema is
also created in SQLite so that the evaluation harness runs on a machine with
no database server. Both backends execute the same SQL statements; the only
difference is the driver.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .config import DATABASE_URL, GENERATED_DIR

DDL = [
    """
    CREATE TABLE IF NOT EXISTS capacity (
        carrier_id TEXT NOT NULL,
        day TEXT NOT NULL,
        capacity_kg INTEGER NOT NULL,
        used_kg INTEGER NOT NULL,
        PRIMARY KEY (carrier_id, day)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS inventory (
        warehouse_id TEXT NOT NULL,
        sku_id TEXT NOT NULL,
        bin_id TEXT NOT NULL,
        qty INTEGER NOT NULL,
        PRIMARY KEY (warehouse_id, sku_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS agent_decision (
        request_id TEXT PRIMARY KEY,
        intent TEXT NOT NULL,
        decision TEXT NOT NULL,
        block_reason TEXT NOT NULL,
        evidence_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
]


ENTITY_TABLES = ("work_orders","purchase_orders","inventory_holds","production_plans","picking_routes",
                 "replenishments","cycle_counts","devices","drafts")
DDL += [f"CREATE TABLE IF NOT EXISTS {name} (job_id TEXT PRIMARY KEY, payload TEXT NOT NULL)" for name in ENTITY_TABLES]
DDL.append("CREATE TABLE IF NOT EXISTS approvals (idempotency_key TEXT PRIMARY KEY,digest TEXT NOT NULL,receipt TEXT NOT NULL)")


def load_entities(cursor,base,ph):
    for name in ENTITY_TABLES:
        file=base/(name+".json")
        if file.exists():
            rows=json.loads(file.read_text(encoding="utf-8"))
            cursor.executemany(f"INSERT INTO {name}(job_id,payload) VALUES ({ph},{ph}) ON CONFLICT(job_id) DO UPDATE SET payload=excluded.payload",
                               [(r["job_id"],json.dumps(r,ensure_ascii=False)) for r in rows])


class SqliteStore:
    backend = "sqlite"

    def __init__(self, path: Path):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        for stmt in DDL:
            self.conn.execute(stmt)
        self.conn.commit()

    def load(self, base: Path = GENERATED_DIR) -> "SqliteStore":
        capacity = json.loads((base / "capacity.json").read_text(encoding="utf-8"))
        inventory = json.loads((base / "inventory.json").read_text(encoding="utf-8"))
        self.conn.executemany(
            "INSERT OR REPLACE INTO capacity (carrier_id, day, capacity_kg, used_kg) VALUES (?, ?, ?, ?)",
            [(r["carrier_id"], r["date"], r["capacity_kg"], r["used_kg"]) for r in capacity],
        )
        self.conn.executemany(
            "INSERT OR REPLACE INTO inventory (warehouse_id, sku_id, bin_id, qty) VALUES (?, ?, ?, ?)",
            [(r["warehouse_id"], r["sku_id"], r["bin_id"], r["qty"]) for r in inventory],
        )
        load_entities(self.conn,base,'?')
        self.conn.commit()
        return self

    def capacity(self, carrier_id: str, day: str) -> tuple[int, int] | None:
        row = self.conn.execute(
            "SELECT capacity_kg, used_kg FROM capacity WHERE carrier_id = ? AND day = ?",
            (carrier_id, day),
        ).fetchone()
        return (row["capacity_kg"], row["used_kg"]) if row else None

    def inventory(self, warehouse_id: str, sku_id: str) -> tuple[str, int] | None:
        row = self.conn.execute(
            "SELECT bin_id, qty FROM inventory WHERE warehouse_id = ? AND sku_id = ?",
            (warehouse_id, sku_id),
        ).fetchone()
        return (row["bin_id"], row["qty"]) if row else None

    def close(self) -> None:
        self.conn.close()


class PostgresStore:
    backend = "postgresql"

    def __init__(self, dsn: str):
        import psycopg  # imported lazily so SQLite-only environments stay light

        self.conn = psycopg.connect(dsn, autocommit=True)
        with self.conn.cursor() as cur:
            for stmt in DDL:
                cur.execute(stmt)

    def load(self, base: Path = GENERATED_DIR) -> "PostgresStore":
        capacity = json.loads((base / "capacity.json").read_text(encoding="utf-8"))
        inventory = json.loads((base / "inventory.json").read_text(encoding="utf-8"))
        with self.conn.transaction(), self.conn.cursor() as cur:
            load_entities(cur,base,'%s')
            cur.executemany(
                "INSERT INTO capacity (carrier_id, day, capacity_kg, used_kg) VALUES (%s, %s, %s, %s)"
                " ON CONFLICT (carrier_id, day) DO UPDATE SET capacity_kg = EXCLUDED.capacity_kg,"
                " used_kg = EXCLUDED.used_kg",
                [(r["carrier_id"], r["date"], r["capacity_kg"], r["used_kg"]) for r in capacity],
            )
            cur.executemany(
                "INSERT INTO inventory (warehouse_id, sku_id, bin_id, qty) VALUES (%s, %s, %s, %s)"
                " ON CONFLICT (warehouse_id, sku_id) DO UPDATE SET bin_id = EXCLUDED.bin_id, qty = EXCLUDED.qty",
                [(r["warehouse_id"], r["sku_id"], r["bin_id"], r["qty"]) for r in inventory],
            )
        return self

    def capacity(self, carrier_id: str, day: str) -> tuple[int, int] | None:
        with self.conn.cursor() as cur:
            cur.execute("SELECT capacity_kg, used_kg FROM capacity WHERE carrier_id = %s AND day = %s",
                        (carrier_id, day))
            row = cur.fetchone()
        return (row[0], row[1]) if row else None

    def inventory(self, warehouse_id: str, sku_id: str) -> tuple[str, int] | None:
        with self.conn.cursor() as cur:
            cur.execute("SELECT bin_id, qty FROM inventory WHERE warehouse_id = %s AND sku_id = %s",
                        (warehouse_id, sku_id))
            row = cur.fetchone()
        return (row[0], row[1]) if row else None

    def close(self) -> None:
        self.conn.close()


def open_store(path: Path | None = None):
    """Persistent connections never reseed a business database at startup."""
    if DATABASE_URL and path is None:
        return PostgresStore(DATABASE_URL)
    if path is None:
        return SqliteStore(":memory:").load()
    existed = path.exists()
    store = SqliteStore(path)
    return store if existed else store.load()
