"""Explicit demo-database provisioning for the offline compose deployment."""

from .config import DATABASE_URL
from .store import PostgresStore


def main():
    if not DATABASE_URL:
        raise RuntimeError("需要指定独立的演示数据库")
    store = PostgresStore(DATABASE_URL)
    try:
        with store.conn.transaction(), store.conn.cursor() as cur:
            cur.execute("LOCK TABLE inventory, capacity IN EXCLUSIVE MODE")
            cur.execute(
                "SELECT EXISTS(SELECT 1 FROM inventory) OR EXISTS(SELECT 1 FROM capacity)"
            )
            if not cur.fetchone()[0]:
                store.load()
    finally:
        store.close()


if __name__ == "__main__":
    main()
