"""Pydantic contracts shared by every agent and by the evaluation harness.

Every agent boundary is typed. A downstream agent never receives a free-form
dict, and the model layer is only allowed to fill these schemas, never to
invent fields.
"""

from __future__ import annotations

from enum import Enum
from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, field_validator, model_validator


def _calendar_day(value: str) -> str:
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期须采用 YYYY-MM-DD")
    return value


CalendarDay = Annotated[str, AfterValidator(_calendar_day)]


class Region(str, Enum):
    GUANZHONG = "关中"
    SHANBEI = "陕北"
    SHANNAN = "陕南"
    EXTERNAL = "省外"


class CarrierType(str, Enum):
    LINE = "专线"
    REGIONAL_LTL = "区域零担"
    WAREHOUSE_DIST = "仓配一体"


class BinType(str, Enum):
    HEAVY = "重型货架"
    LIGHT = "轻型货架"
    FLOOR = "地堆"


class Decision(str, Enum):
    ISSUE = "issue"
    BLOCK = "block"


class BlockReason(str, Enum):
    REVIEW_REJECTED = "REVIEW_REJECTED"
    TASK_CONFLICT = "TASK_CONFLICT"
    STOCKTAKE_MISMATCH = "STOCKTAKE_MISMATCH"
    NO_LANE = "NO_LANE"
    RATE_EXPIRED = "RATE_EXPIRED"
    TIER_AMBIGUOUS = "TIER_AMBIGUOUS"
    CLAUSE_MISSING = "CLAUSE_MISSING"
    STOCK_SHORT = "STOCK_SHORT"
    BIN_UNAVAILABLE = "BIN_UNAVAILABLE"
    CAPACITY_SHORT = "CAPACITY_SHORT"
    CUTOFF_MISSED = "CUTOFF_MISSED"
    NONE = "NONE"


class City(BaseModel):
    name: str
    region: Region
    lat: float
    lon: float


class Carrier(BaseModel):
    carrier_id: str
    name: str
    kind: CarrierType
    daily_capacity_kg: int
    on_time_rate: float = Field(ge=0, le=1)


class RateTier(BaseModel):
    upper_kg: int = Field(gt=0)
    rate_per_kg: float = Field(gt=0)


class FeeTier(BaseModel):
    """Flat fee per shipment, selected by chargeable weight band."""

    upper_kg: int = Field(gt=0)
    fee: float = Field(ge=0)


class RateCard(BaseModel):
    """One versioned contract rate on one lane for one carrier."""

    contract_id: str
    version: int = Field(ge=1)
    lane_id: str
    carrier_id: str
    effective_from: str
    effective_to: str
    heavy_rate_per_kg: float = Field(gt=0)
    light_rate_per_m3: float = Field(gt=0)
    min_charge: float = Field(gt=0)
    tiers: list[RateTier]
    pickup_fee: float = Field(ge=0)
    delivery_tiers: list[FeeTier]
    upstairs_fee: float = Field(ge=0)
    insurance_rate: float = Field(ge=0, le=1)
    transit_days: int = Field(ge=1, le=15)
    cutoff_hour: int = Field(ge=0, le=23)

    @field_validator("tiers")
    @classmethod
    def tiers_sorted(cls, value: list[RateTier]) -> list[RateTier]:
        if not value:
            raise ValueError("rate card requires at least one weight tier")
        if [t.upper_kg for t in value] != sorted(t.upper_kg for t in value):
            raise ValueError("weight tiers must be ascending")
        return value

    def row_ref(self) -> str:
        return f"{self.contract_id}@v{self.version}#{self.lane_id}"


class Lane(BaseModel):
    lane_id: str
    origin: str
    destination: str
    distance_km: int
    region: Region


class Bin(BaseModel):
    warehouse_id: str
    bin_id: str
    bin_type: BinType
    capacity_m3: float
    used_m3: float = 0.0

    @property
    def free_m3(self) -> float:
        return round(self.capacity_m3 - self.used_m3, 4)


class Warehouse(BaseModel):
    warehouse_id: str
    name: str
    city: str
    dock_slots: int
    cutoff_hour: int = Field(ge=0, le=23)
    bins: list[Bin]


class Sku(BaseModel):
    sku_id: str
    name: str
    unit_weight_kg: float
    unit_volume_m3: float
    category: str


class InventoryRow(BaseModel):
    warehouse_id: str
    sku_id: str
    bin_id: str
    qty: int


class Inquiry(BaseModel):
    """Structured form of a customer inquiry.

    In production the text form is parsed by the intake node; the evaluation
    harness feeds the structured form directly so that pricing is measured
    independently from text extraction quality.
    """

    inquiry_id: str
    origin: str
    destination: str
    weight_kg: float = Field(gt=0)
    volume_m3: float | None = Field(default=None, ge=0)
    pieces: int = Field(default=1, ge=1)
    pickup: bool | None = None
    delivery: bool | None = None
    upstairs: bool = False
    floor: int = Field(default=0, ge=0)
    insured: bool = False
    declared_value: float = Field(default=0.0, ge=0)
    quote_date: CalendarDay
    preferred: Literal["cost", "transit", "none"] = "none"


class ChargeBreakdown(BaseModel):
    chargeable_kg: float
    applied_tier_upper_kg: int
    applied_rate_per_kg: float
    linehaul: float
    pickup_fee: float
    delivery_fee: float
    upstairs_fee: float
    insurance_fee: float
    total: float


class QuoteResult(BaseModel):
    inquiry_id: str
    decision: Decision
    block_reason: BlockReason = BlockReason.NONE
    carrier_id: str | None = None
    contract_id: str | None = None
    contract_version: int | None = None
    lane_id: str | None = None
    breakdown: ChargeBreakdown | None = None
    total_cents: int | None = None
    transit_days: int | None = None
    warnings: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)


class WarehouseTask(BaseModel):
    task_id: str
    warehouse_id: str
    sku_id: str
    qty: int = Field(ge=0)
    direction: Literal["inbound", "outbound", "stocktake"]
    ship_date: CalendarDay
    required_before_hour: int | None = Field(default=None, ge=0, le=23)

    @model_validator(mode="after")
    def positive_movement(self):
        if self.direction != "stocktake" and self.qty == 0:
            raise ValueError("出入库数量必须为正数")
        return self


class WarehouseResult(BaseModel):
    task_id: str
    decision: Decision
    block_reason: BlockReason = BlockReason.NONE
    bin_id: str | None = None
    allocated_qty: int = 0
    warnings: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)


class SupplyTask(BaseModel):
    task_id: str
    lane_id: str
    ship_date: CalendarDay
    weight_kg: float = Field(gt=0)
    required_days: int | None = Field(default=None, ge=1, le=15)
    carrier_id: str | None = None


class SupplyResult(BaseModel):
    task_id: str
    decision: Decision
    block_reason: BlockReason = BlockReason.NONE
    carrier_id: str | None = None
    remaining_capacity_kg: int | None = None
    warnings: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)


class AgentTrace(BaseModel):
    agent: str
    step: str
    summary: str
    ok: bool = True


class Proposal(BaseModel):
    status: Literal["已核价", "待确认"]
    text: str
    evidence: list[str]
    prompt_version: str
    mode: Literal["rules", "model", "rules_fallback"]
    warning: str | None = None


class SupervisorOutput(BaseModel):
    request_id: str
    intent: Literal["quote", "warehouse", "supply", "mixed"]
    decision: Decision
    block_reason: BlockReason = BlockReason.NONE
    quote: QuoteResult | None = None
    warehouse: WarehouseResult | None = None
    supply: SupplyResult | None = None
    trace: list[AgentTrace] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
