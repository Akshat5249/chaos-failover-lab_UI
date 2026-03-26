# 🔥 Chaos & Failover Lab — PostgreSQL Primary-Replica

A self-contained lab to simulate real-world PostgreSQL primary failure, execute failover to a streaming replica, and measure **RTO** (Recovery Time Objective) and **RPO** (Recovery Point Objective).

---

## Architecture

```mermaid
graph LR
    subgraph Docker Network — pgnet
        P["🟢 pg_primary<br/>PostgreSQL 16<br/>Port 5432"]
        R["🔵 pg_replica<br/>PostgreSQL 16 Standby<br/>Port 5433"]
    end

    W["📝 writer.py<br/>Continuous INSERTs"] --> P
    P -- "Async WAL<br/>Streaming" --> R
    C["💥 chaos.py"] -- "docker stop" --> P
    C -- "pg_ctl promote" --> R
    M["📊 metrics.py"] --> R
```

### Replication Mode
- **Asynchronous streaming replication** — the primary commits without waiting for the replica, providing low latency but allowing a small window of potential data loss during failure.

---

## Quick Start

### Prerequisites
- Docker & Docker Compose
- Python 3.9+ with `pip`

### 1. Start the cluster

```bash
cd SRE_DEMO
docker compose up -d
```

Wait ~15 seconds for the replica to finish `pg_basebackup` and start streaming.

### 2. Verify replication

```bash
# Primary should show one streaming replica
docker exec pg_primary psql -U postgres -c \
  "SELECT client_addr, state FROM pg_stat_replication;"

# Replica should return TRUE (it's in recovery mode)
docker exec pg_replica psql -U postgres -c \
  "SELECT pg_is_in_recovery();"
```

### 3. Install Python dependencies

```bash
pip install -r scripts/requirements.txt
```

### 4. Run the full chaos experiment (automated)

```bash
cd scripts
python chaos.py --warmup 10 --interval 0.2
```

This will:
1. Write data to the primary for 10 seconds
2. Kill the primary container
3. Promote the replica
4. Verify writes on the new primary
5. Calculate and print RTO & RPO metrics
6. Generate a timeline visualization

### 5. View results

```
logs/
├── write_log.json        # Every write attempt with timestamps
├── metrics_report.json   # RTO, RPO, lost transactions
├── chaos_report.json     # Full experiment summary
└── timeline.png          # Visual timeline (bonus)
```

---

## Manual Step-by-Step

If you prefer to run each step manually:

```bash
# 1. Start writer
python scripts/writer.py --interval 0.2

# 2. In another terminal — kill primary
docker stop --time=0 pg_primary

# 3. Promote replica
docker exec pg_replica su postgres -c \
  "pg_ctl promote -D /var/lib/postgresql/data"

# 4. Verify new primary accepts writes
docker exec pg_replica psql -U postgres -d chaos_lab -c \
  "INSERT INTO events (payload, source) VALUES ('manual-test', 'new_primary');"

# 5. Calculate metrics
python scripts/metrics.py --recovery-ts "$(date -u +%Y-%m-%dT%H:%M:%S%z)"
```

---

## File Structure

```
SRE_DEMO/
├── docker-compose.yml          # Primary + Replica containers
├── primary/
│   ├── postgresql.conf         # WAL & replication settings
│   ├── pg_hba.conf             # Auth rules (replication access)
│   └── init.sh                 # Creates replicator role & events table
├── replica/
│   └── start.sh                # pg_basebackup bootstrap & standby config
├── scripts/
│   ├── requirements.txt        # Python dependencies
│   ├── writer.py               # Continuous data writer
│   ├── chaos.py                # Automated chaos orchestrator
│   ├── metrics.py              # RTO/RPO calculator
│   └── visualize.py            # Timeline visualization (bonus)
└── README.md
```

---

## Metrics Explained

| Metric | Definition | Calculation |
|--------|-----------|-------------|
| **RTO** | Recovery Time Objective | Time from primary failure → first successful write on new primary |
| **RPO** | Recovery Point Objective | Time gap between last primary write and last replicated row |
| **Lost TX** | Lost Transactions | Count of rows written to primary but not replicated |

---

## Cleanup

```bash
docker compose down -v   # Stop containers and remove volumes
```

---

## Tech Stack

| Component | Tool |
|-----------|------|
| Database | PostgreSQL 16 Alpine |
| Containers | Docker Compose |
| Replication | Streaming (async) |
| Scripting | Python 3.9+ / psycopg2 |
| Visualization | Matplotlib |
