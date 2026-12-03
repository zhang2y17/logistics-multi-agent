"""Read-only snapshot queries exposed over MCP; every reply carries a source reference."""

import json
from datetime import date
from pydantic import BaseModel, ConfigDict, Field
from .config import GENERATED_DIR


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Route(Query):
    origin: str = Field(min_length=1, max_length=12)
    destination: str = Field(min_length=1, max_length=12)


class Contract(Query):
    contract_id: str = Field(pattern=r"^CT[0-9]{6}$")
    version: int = Field(ge=1)


class Sku(Query):
    sku_id: str = Field(pattern=r"^SKU[0-9]{4}$")


class Inventory(Sku):
    warehouse_id: str = Field(pattern=r"^WH-[A-Z]{2}$")


class Bin(Query):
    bin_id: str = Field(pattern=r"^WH-[A-Z]{2}-[重轻地][0-9]{2}$")


class Capacity(Query):
    lane_id: str = Field(pattern=r"^L[0-9]{4}$")
    day: date


class ReadOnlyTools:
    read_only = True

    def __init__(self, base=GENERATED_DIR):
        self.data = {
            k: json.loads((base / f"{k}.json").read_text(encoding="utf-8"))
            for k in (
                "cities",
                "lanes",
                "rate_cards",
                "skus",
                "inventory",
                "warehouses",
                "capacity",
            )
        }
        self.cities = {r["name"] for r in self.data["cities"]}
        self.warehouses = {r["warehouse_id"] for r in self.data["warehouses"]}

    def reply(self, table, rows, key):
        return {"rows": rows, "evidence": [f"{table}.json#{key}"]}

    def route(self, query: Route):
        if {query.origin, query.destination} - self.cities:
            raise ValueError("城市不在示范线路目录内")
        rows = [
            r
            for r in self.data["lanes"]
            if (r["origin"], r["destination"]) == (query.origin, query.destination)
        ]
        return self.reply("lanes", rows, f"{query.origin}-{query.destination}")

    def contract(self, query: Contract):
        rows = [
            r
            for r in self.data["rate_cards"]
            if (r["contract_id"], r["version"]) == (query.contract_id, query.version)
        ]
        return self.reply("rate_cards", rows, f"{query.contract_id}@{query.version}")

    def inventory(self, query: Inventory):
        if query.warehouse_id not in self.warehouses:
            raise ValueError("仓号不在目录内")
        rows = [
            r
            for r in self.data["inventory"]
            if (r["warehouse_id"], r["sku_id"]) == (query.warehouse_id, query.sku_id)
        ]
        return self.reply("inventory", rows, f"{query.warehouse_id}/{query.sku_id}")

    def bin(self, query: Bin):
        if query.bin_id[:5] not in self.warehouses:
            raise ValueError("库位前缀不在目录内")
        rows = [
            b
            for w in self.data["warehouses"]
            for b in w["bins"]
            if b["bin_id"] == query.bin_id
        ]
        return self.reply("warehouses", rows, query.bin_id)

    def capacity(self, query: Capacity):
        day = query.day.isoformat()
        carriers = {
            r["carrier_id"]
            for r in self.data["rate_cards"]
            if r["lane_id"] == query.lane_id
            and r["effective_from"] <= day <= r["effective_to"]
        }
        rows = [
            r
            for r in self.data["capacity"]
            if r["carrier_id"] in carriers and r["date"] == day
        ]
        result = self.reply("capacity", rows, f"{query.lane_id}/{day}")
        result["evidence"].append(f"rate_cards.json#{query.lane_id}/{day}")
        return result

    def sku(self, query: Sku):
        return self.reply(
            "skus",
            [r for r in self.data["skus"] if r["sku_id"] == query.sku_id],
            query.sku_id,
        )


def create_mcp():
    from fastmcp import FastMCP

    catalog = ReadOnlyTools()
    app = FastMCP("物流只读查询")
    for name in ("route", "contract", "inventory", "bin", "capacity", "sku"):
        app.tool(
            getattr(catalog, name),
            name=name,
            annotations={"readOnlyHint": True, "destructiveHint": False},
        )
    return app


if __name__ == "__main__":
    create_mcp().run(transport="http", host="0.0.0.0", port=8081)
