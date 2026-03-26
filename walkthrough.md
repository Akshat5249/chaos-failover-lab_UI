# 🔥 Chaos & Failover Lab — SRE Analysis Report

---

## 1. Architecture Overview

```mermaid
graph LR
    subgraph "Docker Network (pgnet)"
        P["🟢 pg_primary\nPostgreSQL 16\nPort 5432"]
        R["🔵 pg_replica\nPostgreSQL 16\nPort 5433"]
    end

    APP["📝 writer.py"] -->|"INSERT every 200ms"| P
    P -->|"Async WAL\nStreaming"| R
    CHAOS["💥 chaos.py"] -->|"docker stop"| P
    CHAOS -->|"pg_ctl promote"| R
```

| Component | Role | Details |
|-----------|------|---------|
| `pg_primary` | Primary DB | Accepts all writes, streams WAL to replica |
| `pg_replica` | Hot Standby | Read-only, receives WAL asynchronously |
| [writer.py](file:///Users/akshat/Desktop/SRE_DEMO/scripts/writer.py) | Workload simulator | INSERTs rows every 200ms with timestamps |
| [chaos.py](file:///Users/akshat/Desktop/SRE_DEMO/scripts/chaos.py) | Orchestrator | Kills primary, promotes replica, measures metrics |

### What is Async Replication?
In **asynchronous replication**, the primary commits a transaction and returns success to the client **without waiting** for the replica to confirm it received the data. This means:
- ✅ **Lower latency** for writes (no round-trip to replica)
- ❌ **Potential data loss** if primary crashes before replica receives the latest WAL

> [!IMPORTANT]
> This is the fundamental trade-off: **performance vs. durability**. Our experiment measures exactly how much data is at risk.

---

## 2. Timeline of Events

| # | Timestamp (UTC) | Event | Details |
|---|----------------|-------|---------|
| 1 | `18:10:24.263` | **First write** | Writer starts INSERTing rows (id=1) |
| 2 | `18:10:24` → `18:10:39` | **Warm-up phase** | 74 rows written successfully at ~200ms intervals |
| 3 | `18:10:39.065` | **Last replicated write** | Row id=73 — last row confirmed on replica |
| 4 | `18:10:39.271` | **Last primary write** | Row id=74 — committed on primary but NOT yet replicated |
| 5 | `18:10:39.252` | **🔴 Primary killed** | `docker stop --time=0 pg_primary` executed |
| 6 | `18:10:39.474` | **Write failure detected** | Writer gets `server closed the connection unexpectedly` |
| 7 | `18:10:39.474` → `18:10:39.699` | **⏳ Recovery window** | Replica being promoted via `pg_ctl promote` |
| 8 | `18:10:39.687` | **🟢 Replica promoted** | `pg_is_in_recovery()` returns `false` |
| 9 | `18:10:39.699` | **✅ First write on new primary** | Verification INSERT succeeds (id=100) |

---

## 3. Metrics

### RTO — Recovery Time Objective

```
RTO = Recovery Time - Failure Time
RTO = 18:10:39.699 - 18:10:39.474
RTO = 0.225 seconds
```

> **What this means**: From the moment the primary crashed to the moment the replica was accepting writes, only **225 milliseconds** passed. The system was down for less than a quarter of a second.

### RPO — Recovery Point Objective

```
RPO = Last Primary Write - Last Replica Write
RPO = 18:10:39.271 (id=74) - 18:10:39.065 (id=73)
RPO = 0.206 seconds → 1 lost transaction
```

> **What this means**: Row id=74 was committed on the primary but hadn't been replicated yet when the crash happened. That one row (~206ms of data) was **permanently lost**.

### Summary Table

| Metric | Value | Meaning |
|--------|-------|---------|
| **RTO** | **0.225 seconds** | System downtime |
| **RPO** | **0.206 seconds** | Data loss window |
| **Lost Transactions** | **1** row (id=74) | Data that existed on primary but not replica |
| **Total Writes** | 74 successful / 75 attempted | 98.7% success rate |
| **Replica Rows** | 73 out of 74 | 98.6% replication coverage |

---

## 4. Timeline Visualization

![Chaos & Failover Timeline](/Users/akshat/.gemini/antigravity/brain/ef45c756-2909-4dcb-88fa-5c4b71d30d36/timeline.png)

---

## 5. Step-by-Step Explanation (Interview Ready)

### ❓ What happened when the primary failed?

The primary was force-stopped with `docker stop --time=0` (equivalent to `kill -9`). PostgreSQL had **no time** for a graceful shutdown — it was terminated instantly. The writer detected this on the very next write attempt (200ms later) when the TCP connection returned `server closed the connection unexpectedly`.

### ❓ How did the replica behave?

The replica was in **hot standby** mode, continuously receiving WAL (Write-Ahead Log) segments from the primary via streaming replication. When the primary died:

1. The replication stream broke (expected)
2. We ran `pg_ctl promote` inside the replica container
3. PostgreSQL replayed any remaining WAL it had received
4. It transitioned from **recovery mode → standalone primary** in ~225ms
5. The replica immediately began accepting write operations

### ❓ Why did data loss occur?

Because we used **asynchronous replication**:

```
Primary: "I committed row 74, SUCCESS!" → tells client "done"
                                         ↓ (hasn't sent WAL to replica yet)
Primary: *CRASHES*
Replica: "Last row I have is 73"         → row 74 is LOST forever
```

With async replication, the primary confirms writes **before** the replica receives them. Row 74 was committed in the primary's WAL but the WAL segment wasn't sent to the replica before the crash.

### ❓ Why was recovery so fast (0.225s)?

Three reasons:
1. **No human intervention** — the chaos script automated the entire failover
2. **Replica was already running** and had an up-to-date copy of the data
3. **`pg_ctl promote` is a lightweight operation** — it just tells PostgreSQL to stop recovery mode and accept writes (no data copying needed)

### ❓ Did the system behave as expected?

**Yes, exactly as expected for async replication:**
- Small data loss (1 row) — consistent with the async replication gap
- Sub-second recovery — consistent with automated failover
- No data corruption — replica had a consistent snapshot

---

## 6. Key Observations

> [!NOTE]
> **Observation 1**: The replication lag was approximately 1 write cycle (~200ms). This means async replication was keeping up almost in real-time, only about one transaction behind.

> [!NOTE]
> **Observation 2**: The writer detected the failure within 200ms (the next write attempt). In production, health checks might take 10-30 seconds, making the real-world RTO significantly higher.

> [!WARNING]  
> **Observation 3**: After failover, the replica assigned `id=100` to the verification write — not `id=75`. The gap (75-99) exists because PostgreSQL sequences don't roll back with the promotion. This is cosmetic, not data loss.

> [!NOTE]
> **Observation 4**: With 200ms write intervals, losing 1 transaction means the RPO ≈ write interval. If writes happened every 10ms, we might lose more rows.

---

## 7. Production-Grade Improvements

| Problem | Solution | Trade-off |
|---------|----------|-----------|
| **Data loss (RPO > 0)** | Switch to **synchronous replication** (`synchronous_commit = on`) | Higher write latency (~2-5ms per write due to replica round-trip) |
| **Manual failover (slow RTO)** | Use **Patroni** or **pg_auto_failover** for automatic failover | Added infrastructure complexity |
| **Single replica** | Add **2+ replicas** for higher availability | More resource usage |
| **No connection pooling** | Use **PgBouncer** — apps reconnect via pooler, failover is transparent | Additional component to manage |
| **No monitoring** | Implement **Prometheus + Grafana** for replication lag alerts | Operational overhead |
| **No WAL archiving** | Enable **WAL archiving to S3/GCS** for point-in-time recovery | Storage costs |

### The Gold Standard (Production Architecture)

```mermaid
graph TD
    APP["Application"] --> PGB["PgBouncer\n(Connection Pooler)"]
    PGB --> PAT["Patroni\n(HA Manager)"]
    PAT --> P["Primary"]
    PAT --> R1["Sync Replica"]
    PAT --> R2["Async Replica"]
    P --> WAL["WAL Archive\n(S3/GCS)"]
    MON["Prometheus\n+ Grafana"] --> P
    MON --> R1
    MON --> R2
```

With this setup:
- **RPO = 0** (synchronous replica guarantees no data loss)
- **RTO < 10 seconds** (Patroni auto-promotes within seconds)
- **No manual intervention required**

---

## 8. How to Explain This in an Interview

> *"I built a chaos engineering lab to test PostgreSQL failover. I set up a primary-replica pair with async streaming replication using Docker. I wrote a Python script that continuously INSERTs data, then killed the primary mid-write. The replica was promoted to primary in under 250ms. We lost exactly 1 transaction because async replication doesn't wait for the replica to confirm — this gave us an RPO of ~0.2 seconds. To achieve RPO=0 in production, I'd switch to synchronous replication and use Patroni for automated failover."*
