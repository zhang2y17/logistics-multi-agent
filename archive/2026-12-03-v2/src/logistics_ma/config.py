"""Global configuration for the logistics multi-agent system."""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
GENERATED_DIR = DATA_DIR / "generated"
EVAL_DIR = DATA_DIR / "eval"
DOCS_DIR = PROJECT_ROOT / "docs"

# Frozen seed. Every generated business record derives from this value, so a
# fresh clone reproduces byte-identical datasets and evaluation denominators.
DATA_SEED = 20261203

# Volumetric conversion used by the pricing kernel. Regional LTL operators in
# Shaanxi commonly quote 1:250 for general cargo; it is configurable per
# contract in production.
VOLUMETRIC_KG_PER_M3 = 250.0

# Version 2 evaluation counts. Additional work-order controls are built separately.
QUOTE_CASE_COUNT = 800
EXCEPTION_CASE_COUNT = 512
EXCEPTION_CONTROL_COUNT = 80
EVIDENCE_QUOTE_COUNT = 400
EVIDENCE_WAREHOUSE_COUNT = 200
EVIDENCE_SUPPLY_COUNT = 200

# Model endpoint. The system speaks the OpenAI-compatible chat protocol, which
# is served by local compatible endpoints. When no endpoint is configured the
# agents fall back to deterministic rule execution and the evaluation report
# records mode="rules".
AI_BASE_URL = os.environ.get("AI_BASE_URL", "").strip()
AI_MODEL = os.environ.get("AI_MODEL", "").strip()
AI_API_KEY = os.environ.get("AI_API_KEY", "").strip()
AI_TIMEOUT = float(os.environ.get("AI_TIMEOUT", "12"))

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
