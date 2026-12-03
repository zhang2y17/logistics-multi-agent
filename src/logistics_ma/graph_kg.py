"""RDF knowledge graph over contracts, lanes and warehouse bins.

PyOxigraph holds the graph and every retrieval goes through SPARQL. The graph
is a derived view: the authoritative records live in PostgreSQL, and the graph
can be rebuilt from a snapshot at any time.
"""

from __future__ import annotations

import json
from pathlib import Path

from pyoxigraph import Literal, NamedNode, Quad, Store

from .config import GENERATED_DIR

LG = "https://example.org/lg#"
RDF_TYPE = NamedNode("http://www.w3.org/1999/02/22-rdf-syntax-ns#type")
PREFIX = f"PREFIX lg: <{LG}>\n"


def _iri(kind: str, ident: str) -> NamedNode:
    return NamedNode(f"{LG}{kind}/{ident}")


def _s(value) -> Literal:
    return Literal(str(value))


def _f(value) -> Literal:
    return Literal(float(value))


def _i(value) -> Literal:
    return Literal(int(value))


def _add(store: Store, triple: tuple) -> None:
    store.add(Quad(*triple))


def load_json(path: Path):
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


class KnowledgeGraph:
    """Read-only RDF view of lanes, carriers, contract rates and bins."""

    def __init__(self, store: Store):
        self.store = store

    @classmethod
    def from_files(cls, base: Path = GENERATED_DIR) -> "KnowledgeGraph":
        store = Store()
        lanes = load_json(base / "lanes.json")
        carriers = load_json(base / "carriers.json")
        cards = load_json(base / "rate_cards.json")
        warehouses = load_json(base / "warehouses.json")
        skus = load_json(base / "skus.json")

        for lane in lanes:
            node = _iri("Lane", lane["lane_id"])
            _add(store, (node, RDF_TYPE, NamedNode(LG + "Lane")))
            _add(store, (node, NamedNode(LG + "laneId"), _s(lane["lane_id"])))
            _add(store, (node, NamedNode(LG + "origin"), _s(lane["origin"])))
            _add(store, (node, NamedNode(LG + "destination"), _s(lane["destination"])))
            _add(store, (node, NamedNode(LG + "distanceKm"), _i(lane["distance_km"])))
            _add(store, (node, NamedNode(LG + "region"), _s(lane["region"])))

        for carrier in carriers:
            node = _iri("Carrier", carrier["carrier_id"])
            _add(store, (node, RDF_TYPE, NamedNode(LG + "Carrier")))
            _add(store, (node, NamedNode(LG + "carrierId"), _s(carrier["carrier_id"])))
            _add(store, (node, NamedNode(LG + "name"), _s(carrier["name"])))
            _add(store, (node, NamedNode(LG + "kind"), _s(carrier["kind"])))
            _add(store, (node, NamedNode(LG + "capacityKg"), _i(carrier["daily_capacity_kg"])))
            _add(store, (node, NamedNode(LG + "onTimeRate"), _f(carrier["on_time_rate"])))

        for card in cards:
            key = f"{card['contract_id']}@v{card['version']}"
            node = _iri("Contract", key)
            _add(store, (node, RDF_TYPE, NamedNode(LG + "Contract")))
            _add(store, (node, NamedNode(LG + "contractId"), _s(card["contract_id"])))
            _add(store, (node, NamedNode(LG + "version"), _i(card["version"])))
            _add(store, (node, NamedNode(LG + "onLane"), _iri("Lane", card["lane_id"])))
            _add(store, (node, NamedNode(LG + "carrier"), _iri("Carrier", card["carrier_id"])))
            _add(store, (node, NamedNode(LG + "effectiveFrom"), _s(card["effective_from"])))
            _add(store, (node, NamedNode(LG + "effectiveTo"), _s(card["effective_to"])))
            _add(store, (node, NamedNode(LG + "heavyRate"), _f(card["heavy_rate_per_kg"])))
            _add(store, (node, NamedNode(LG + "lightRate"), _f(card["light_rate_per_m3"])))
            _add(store, (node, NamedNode(LG + "minCharge"), _f(card["min_charge"])))
            _add(store, (node, NamedNode(LG + "pickupFee"), _f(card["pickup_fee"])))
            _add(store, (node, NamedNode(LG + "upstairsFee"), _f(card["upstairs_fee"])))
            _add(store, (node, NamedNode(LG + "insuranceRate"), _f(card["insurance_rate"])))
            _add(store, (node, NamedNode(LG + "transitDays"), _i(card["transit_days"])))
            _add(store, (node, NamedNode(LG + "cutoffHour"), _i(card["cutoff_hour"])))
            for tier in card["tiers"]:
                row = _iri("RateRow", f"{key}-{tier['upper_kg']}")
                _add(store, (row, RDF_TYPE, NamedNode(LG + "RateRow")))
                _add(store, (row, NamedNode(LG + "contract"), node))
                _add(store, (row, NamedNode(LG + "upperKg"), _i(tier["upper_kg"])))
                _add(store, (row, NamedNode(LG + "ratePerKg"), _f(tier["rate_per_kg"])))
            for tier in card["delivery_tiers"]:
                row = _iri("DeliveryTier", f"{key}-{tier['upper_kg']}")
                _add(store, (row, RDF_TYPE, NamedNode(LG + "DeliveryTier")))
                _add(store, (row, NamedNode(LG + "contract"), node))
                _add(store, (row, NamedNode(LG + "upperKg"), _i(tier["upper_kg"])))
                _add(store, (row, NamedNode(LG + "fee"), _f(tier["fee"])))

        for sku in skus:
            snode = _iri("Sku", sku["sku_id"])
            _add(store, (snode, RDF_TYPE, NamedNode(LG + "Sku")))
            _add(store, (snode, NamedNode(LG + "skuId"), _s(sku["sku_id"])))
            _add(store, (snode, NamedNode(LG + "skuName"), _s(sku["name"])))
            _add(store, (snode, NamedNode(LG + "unitWeightKg"), _f(sku["unit_weight_kg"])))
            _add(store, (snode, NamedNode(LG + "unitVolumeM3"), _f(sku["unit_volume_m3"])))

        for warehouse in warehouses:
            wnode = _iri("Warehouse", warehouse["warehouse_id"])
            _add(store, (wnode, RDF_TYPE, NamedNode(LG + "Warehouse")))
            _add(store, (wnode, NamedNode(LG + "warehouseId"), _s(warehouse["warehouse_id"])))
            _add(store, (wnode, NamedNode(LG + "city"), _s(warehouse["city"])))
            _add(store, (wnode, NamedNode(LG + "name"), _s(warehouse["name"])))
            _add(store, (wnode, NamedNode(LG + "cutoffHour"), _i(warehouse["cutoff_hour"])))
            for b in warehouse["bins"]:
                bnode = _iri("Bin", b["bin_id"])
                _add(store, (bnode, RDF_TYPE, NamedNode(LG + "Bin")))
                _add(store, (bnode, NamedNode(LG + "binId"), _s(b["bin_id"])))
                _add(store, (bnode, NamedNode(LG + "inWarehouse"), wnode))
                _add(store, (bnode, NamedNode(LG + "binType"), _s(b["bin_type"])))
                _add(store, (bnode, NamedNode(LG + "capacityM3"), _f(b["capacity_m3"])))
                _add(store, (bnode, NamedNode(LG + "usedM3"), _f(b["used_m3"])))

        for row in load_json(base / "inventory.json"):
            node = _iri("Stock", row["warehouse_id"] + "-" + row["sku_id"])
            _add(store, (node, NamedNode(LG + "sku"), _iri("Sku", row["sku_id"])))
            _add(store, (node, NamedNode(LG + "bin"), _iri("Bin", row["bin_id"])))
            _add(store, (node, NamedNode(LG + "quantity"), _i(row["qty"])))
        for kind in ("work_orders","purchase_orders","inventory_holds","production_plans",
                     "picking_routes","replenishments","cycle_counts","devices","drafts"):
            path = base / f"{kind}.json"
            if not path.exists():  # v1 snapshots contain no planning shifts
                continue
            for row in load_json(path):
                node = _iri(kind, row["job_id"])
                _add(store, (node, NamedNode(LG+"job"), _s(row["job_id"])))
                _add(store, (node, NamedNode(LG+"kind"), _s(kind)))
                _add(store, (node, NamedNode(LG+"facts"), _s(json.dumps(row, ensure_ascii=False))))
        return cls(store)

    def work_records(self, job_id):
        query = PREFIX + "SELECT ?kind ?facts WHERE { ?r lg:job %s ; lg:kind ?kind ; lg:facts ?facts }" % _s(job_id)
        return {r["kind"].value: json.loads(r["facts"].value) for r in self.store.query(query)}

    def contracts_for(self, origin: str, destination: str, quote_date: str) -> list[dict]:
        """Return every contract valid on the quote date for one directional lane."""
        query = PREFIX + """
        SELECT ?cid ?version ?carrier ?laneId ?from ?to ?heavy ?light ?minCharge ?pickup ?upstairs ?insRate ?transit ?cutoff
        WHERE {
          ?lane a lg:Lane ; lg:laneId ?laneId ; lg:origin ?o ; lg:destination ?d .
          FILTER(?o = %s && ?d = %s)
          ?c a lg:Contract ; lg:onLane ?lane ; lg:contractId ?cid ; lg:version ?version ;
             lg:carrier ?carrier ; lg:effectiveFrom ?from ; lg:effectiveTo ?to ;
             lg:heavyRate ?heavy ; lg:lightRate ?light ; lg:minCharge ?minCharge ;
             lg:pickupFee ?pickup ; lg:upstairsFee ?upstairs ; lg:insuranceRate ?insRate ;
             lg:transitDays ?transit ; lg:cutoffHour ?cutoff .
          FILTER(?from <= %s && ?to >= %s)
        }
        """ % (_s(origin), _s(destination), _s(quote_date), _s(quote_date))

        cards = []
        for row in self.store.query(query):
            contract_iri = _iri("Contract", f"{row['cid'].value}@v{int(row['version'].value)}")
            cards.append({
                "contract_id": row["cid"].value,
                "version": int(row["version"].value),
                "lane_id": row["laneId"].value,
                "carrier_id": row["carrier"].value.rsplit("/", 1)[-1],
                "effective_from": row["from"].value,
                "effective_to": row["to"].value,
                "heavy_rate_per_kg": float(row["heavy"].value),
                "light_rate_per_m3": float(row["light"].value),
                "min_charge": float(row["minCharge"].value),
                "pickup_fee": float(row["pickup"].value),
                "upstairs_fee": float(row["upstairs"].value),
                "insurance_rate": float(row["insRate"].value),
                "transit_days": int(row["transit"].value),
                "cutoff_hour": int(row["cutoff"].value),
                "tiers": self._tiers(contract_iri),
                "delivery_tiers": self._delivery_tiers(contract_iri),
            })
        return cards

    def _tiers(self, contract_iri: NamedNode) -> list[dict]:
        query = PREFIX + """
        SELECT ?upper ?rate WHERE {
          ?r a lg:RateRow ; lg:contract %s ; lg:upperKg ?upper ; lg:ratePerKg ?rate .
        } ORDER BY ?upper
        """ % f"<{contract_iri.value}>"
        return [{"upper_kg": int(r["upper"].value), "rate_per_kg": float(r["rate"].value)}
                for r in self.store.query(query)]

    def _delivery_tiers(self, contract_iri: NamedNode) -> list[dict]:
        query = PREFIX + """
        SELECT ?upper ?fee WHERE {
          ?r a lg:DeliveryTier ; lg:contract %s ; lg:upperKg ?upper ; lg:fee ?fee .
        } ORDER BY ?upper
        """ % f"<{contract_iri.value}>"
        return [{"upper_kg": int(r["upper"].value), "fee": float(r["fee"].value)}
                for r in self.store.query(query)]

    def all_contracts_for_lane(self, origin: str, destination: str) -> list[dict]:
        """Every contract on the lane regardless of effective date.

        Used only by the legacy single-agent baseline, which looks a lane up
        without checking the quote date.
        """
        query = PREFIX + """
        SELECT ?cid ?version ?carrier ?laneId ?from ?to ?heavy ?light ?minCharge ?pickup ?upstairs ?insRate ?transit ?cutoff
        WHERE {
          ?lane a lg:Lane ; lg:laneId ?laneId ; lg:origin ?o ; lg:destination ?d .
          FILTER(?o = %s && ?d = %s)
          ?c a lg:Contract ; lg:onLane ?lane ; lg:contractId ?cid ; lg:version ?version ;
             lg:carrier ?carrier ; lg:effectiveFrom ?from ; lg:effectiveTo ?to ;
             lg:heavyRate ?heavy ; lg:lightRate ?light ; lg:minCharge ?minCharge ;
             lg:pickupFee ?pickup ; lg:upstairsFee ?upstairs ; lg:insuranceRate ?insRate ;
             lg:transitDays ?transit ; lg:cutoffHour ?cutoff .
        }
        """ % (_s(origin), _s(destination))
        cards = []
        for row in self.store.query(query):
            contract_iri = _iri("Contract", f"{row['cid'].value}@v{int(row['version'].value)}")
            cards.append({
                "contract_id": row["cid"].value,
                "version": int(row["version"].value),
                "lane_id": row["laneId"].value,
                "carrier_id": row["carrier"].value.rsplit("/", 1)[-1],
                "effective_from": row["from"].value,
                "effective_to": row["to"].value,
                "heavy_rate_per_kg": float(row["heavy"].value),
                "light_rate_per_m3": float(row["light"].value),
                "min_charge": float(row["minCharge"].value),
                "pickup_fee": float(row["pickup"].value),
                "upstairs_fee": float(row["upstairs"].value),
                "insurance_rate": float(row["insRate"].value),
                "transit_days": int(row["transit"].value),
                "cutoff_hour": int(row["cutoff"].value),
                "tiers": self._tiers(contract_iri),
                "delivery_tiers": self._delivery_tiers(contract_iri),
            })
        return cards

    def sku(self, sku_id: str) -> dict:
        query = PREFIX + """
        SELECT ?name ?weight ?volume WHERE {
          ?s a lg:Sku ; lg:skuId %s ; lg:skuName ?name ; lg:unitWeightKg ?weight ; lg:unitVolumeM3 ?volume .
        }
        """ % _s(sku_id)
        for row in self.store.query(query):
            return {
                "sku_id": sku_id,
                "name": row["name"].value,
                "unit_weight_kg": float(row["weight"].value),
                "unit_volume_m3": float(row["volume"].value),
            }
        raise KeyError(sku_id)

    def lane_id(self, origin: str, destination: str) -> str | None:
        query = PREFIX + """
        SELECT ?laneId WHERE {
          ?lane a lg:Lane ; lg:laneId ?laneId ; lg:origin ?o ; lg:destination ?d .
          FILTER(?o = %s && ?d = %s)
        }
        """ % (_s(origin), _s(destination))
        for row in self.store.query(query):
            return row["laneId"].value
        return None

    def has_contract(self, origin: str, destination: str) -> bool:
        query = PREFIX + """
        SELECT ?cid WHERE {
          ?lane a lg:Lane ; lg:origin ?o ; lg:destination ?d .
          FILTER(?o = %s && ?d = %s)
          ?c a lg:Contract ; lg:onLane ?lane ; lg:contractId ?cid .
        } LIMIT 1
        """ % (_s(origin), _s(destination))
        return any(True for _ in self.store.query(query))

    def carriers_for_lane(self, lane_id: str, day: str | None = None, max_days: int | None = None) -> list[str]:
        query = PREFIX + """
        SELECT DISTINCT ?carrier WHERE {
          ?lane a lg:Lane ; lg:laneId %s .
          ?c a lg:Contract ; lg:onLane ?lane ; lg:carrier ?carrier ; lg:effectiveFrom ?lo ; lg:effectiveTo ?hi ; lg:transitDays ?duration .
          %s %s
        }
        """ % (_s(lane_id), ("FILTER (?lo <= %s && ?hi >= %s)" % (_s(day),_s(day))) if day else "",
               ("FILTER (?duration <= %d)" % int(max_days)) if max_days is not None else "")
        return sorted(row["carrier"].value.rsplit("/", 1)[-1] for row in self.store.query(query))

    def bins(self, warehouse_id: str) -> list[dict]:
        query = PREFIX + """
        SELECT ?binId ?binType ?capacity ?used WHERE {
          ?w a lg:Warehouse ; lg:warehouseId %s .
          ?b a lg:Bin ; lg:inWarehouse ?w ; lg:binId ?binId ; lg:binType ?binType ;
             lg:capacityM3 ?capacity ; lg:usedM3 ?used .
        } ORDER BY ?binId
        """ % _s(warehouse_id)
        return [{
            "bin_id": r["binId"].value,
            "bin_type": r["binType"].value,
            "capacity_m3": float(r["capacity"].value),
            "used_m3": float(r["used"].value),
        } for r in self.store.query(query)]

    def warehouse_city(self, warehouse_id: str) -> str | None:
        query = PREFIX + "SELECT ?city WHERE { ?w a lg:Warehouse ; lg:warehouseId %s ; lg:city ?city . }" % _s(warehouse_id)
        return next((row["city"].value for row in self.store.query(query)), None)

    def warehouse_cutoff(self, warehouse_id: str) -> int:
        query = PREFIX + """
        SELECT ?cutoff WHERE { ?w a lg:Warehouse ; lg:warehouseId %s ; lg:cutoffHour ?cutoff . }
        """ % _s(warehouse_id)
        for row in self.store.query(query):
            return int(row["cutoff"].value)
        raise KeyError(warehouse_id)

    def carrier(self, carrier_id: str) -> dict:
        query = PREFIX + """
        SELECT ?name ?kind ?capacity WHERE {
          ?c a lg:Carrier ; lg:carrierId %s ; lg:name ?name ; lg:kind ?kind ; lg:capacityKg ?capacity .
        }
        """ % _s(carrier_id)
        for row in self.store.query(query):
            return {"carrier_id": carrier_id, "name": row["name"].value,
                    "kind": row["kind"].value, "daily_capacity_kg": int(row["capacity"].value)}
        raise KeyError(carrier_id)
