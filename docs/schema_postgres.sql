-- 合成数据演示库结构
CREATE TABLE IF NOT EXISTS capacity (
        carrier_id TEXT NOT NULL,
        day TEXT NOT NULL,
        capacity_kg INTEGER NOT NULL,
        used_kg INTEGER NOT NULL,
        PRIMARY KEY (carrier_id, day)
    );
CREATE TABLE IF NOT EXISTS inventory (
        warehouse_id TEXT NOT NULL,
        sku_id TEXT NOT NULL,
        bin_id TEXT NOT NULL,
        qty INTEGER NOT NULL,
        PRIMARY KEY (warehouse_id, sku_id)
    );
CREATE TABLE IF NOT EXISTS agent_decision (
        request_id TEXT PRIMARY KEY,
        intent TEXT NOT NULL,
        decision TEXT NOT NULL,
        block_reason TEXT NOT NULL,
        evidence_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
CREATE TABLE IF NOT EXISTS work_orders (job_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS purchase_orders (job_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inventory_holds (job_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS production_plans (job_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS picking_routes (job_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS replenishments (job_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cycle_counts (job_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS devices (job_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drafts (job_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approvals (idempotency_key TEXT PRIMARY KEY,digest TEXT NOT NULL,receipt TEXT NOT NULL);
