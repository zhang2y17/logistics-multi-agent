import json
import pytest
from pydantic import ValidationError
from logistics_ma.tools import (
    Capacity,
    Contract,
    Inventory,
    Bin,
    Sku,
    Route,
    ReadOnlyTools,
)


@pytest.fixture(scope="module")
def catalog():
    return ReadOnlyTools()


def test_all_queries_reference_snapshot(catalog):
    contract = catalog.data["rate_cards"][-1]
    stock = catalog.data["inventory"][0]
    lane = next(x for x in catalog.data["lanes"] if x["lane_id"] == contract["lane_id"])
    before = json.dumps(catalog.data, sort_keys=True)
    queries = [
        (
            catalog.contract,
            Contract(contract_id=contract["contract_id"], version=contract["version"]),
        ),
        (catalog.route, Route(origin=lane["origin"], destination=lane["destination"])),
        (catalog.capacity, Capacity(lane_id=lane["lane_id"], day="2026-12-05")),
        (catalog.sku, Sku(sku_id=stock["sku_id"])),
        (catalog.bin, Bin(bin_id=stock["bin_id"])),
        (
            catalog.inventory,
            Inventory(sku_id=stock["sku_id"], warehouse_id=stock["warehouse_id"]),
        ),
    ]
    for func, query in queries:
        response = func(query)
        assert response["rows"] and response["evidence"]
    assert json.dumps(catalog.data, sort_keys=True) == before


@pytest.mark.parametrize(
    "cls,data",
    [
        (Sku, {"sku_id": "SKU1"}),
        (Capacity, {"lane_id": "xx", "day": "2026-12-01"}),
        (Bin, {"bin_id": "WH-XA-X01"}),
        (Contract, {"contract_id": "CT2", "version": 0}),
    ],
)
def test_invalid_id(cls, data):
    with pytest.raises(ValidationError):
        cls.model_validate(data)


def test_unknown_location(catalog):
    with pytest.raises(ValueError):
        catalog.route(Route(origin="未知", destination="宝鸡"))
    with pytest.raises(ValueError):
        catalog.bin(Bin(bin_id="WH-ZZ-重01"))
