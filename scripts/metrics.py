#!/usr/bin/env python3
"""
=============================================================================
 Metrics — RTO & RPO Calculator
=============================================================================
 This script connects to the replica (after failover) and computes:

   RTO (Recovery Time Objective):
     Time from primary failure → first successful write on the new primary.

   RPO (Recovery Point Objective):
     Data gap between the last write on the old primary and the last
     replicated row available on the replica at failover time.

 It reads the writer's JSON log to find the failure timestamp, then queries
 the replica to find the latest replicated row.

 Usage:
   python metrics.py [--log logs/write_log.json]
                     [--replica-host localhost] [--replica-port 5433]
=============================================================================
"""

import argparse
import json
import sys
from datetime import datetime, timezone

import psycopg2


# =============================================================================
# Defaults
# =============================================================================
DEFAULT_REPLICA_HOST = "localhost"
DEFAULT_REPLICA_PORT = 5433
DEFAULT_DB = "chaos_lab"
DEFAULT_USER = "postgres"
DEFAULT_PASSWORD = "postgres"
DEFAULT_LOG = "logs/write_log.json"


def load_write_log(path):
    """Load the structured write log produced by writer.py."""
    with open(path) as f:
        return json.load(f)


def get_connection(host, port, dbname, user, password):
    """Connect to PostgreSQL with basic retry."""
    for attempt in range(1, 11):
        try:
            conn = psycopg2.connect(
                host=host, port=port, dbname=dbname,
                user=user, password=password,
                connect_timeout=5,
            )
            conn.autocommit = True
            return conn
        except psycopg2.OperationalError:
            import time
            time.sleep(1)
    raise RuntimeError(f"Cannot connect to {host}:{port}")


def parse_ts(ts_str):
    """Parse an ISO-8601 timestamp string into a timezone-aware datetime."""
    if ts_str is None:
        return None
    # Handle various formats from psycopg2 and Python
    ts_str = str(ts_str).strip()
    for fmt in (
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S.%f%z",
        "%Y-%m-%d %H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
    ):
        try:
            dt = datetime.strptime(ts_str, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    raise ValueError(f"Cannot parse timestamp: {ts_str}")


def compute_metrics(log_data, replica_host, replica_port, dbname, user, password,
                    recovery_ts=None):
    """
    Compute RTO and RPO metrics.

    Args:
        log_data:      dict from writer.py's JSON log
        replica_host:  hostname of the replica (now promoted)
        replica_port:  port of the replica
        recovery_ts:   optional ISO string — time when the replica was promoted
                       and became writable. If None, we query the replica for
                       the earliest post-failover write.

    Returns:
        dict with rto_seconds, rpo_seconds, lost_transactions, and details
    """
    # ---- Extract key timestamps from the write log ----
    failure_ts = parse_ts(log_data.get("failure_ts"))
    last_write_ts = parse_ts(log_data.get("last_write_ts"))

    ok_writes = [r for r in log_data.get("log", []) if r["status"] == "ok"]
    failed_writes = [r for r in log_data.get("log", []) if r["status"] != "ok"]

    last_ok_id = ok_writes[-1]["id"] if ok_writes else None

    # ---- Query the replica for the latest replicated row ----
    conn = get_connection(replica_host, replica_port, dbname, user, password)
    with conn.cursor() as cur:
        # Last row on replica (from the primary's writes)
        cur.execute(
            "SELECT id, write_ts FROM events WHERE source = 'primary' "
            "ORDER BY id DESC LIMIT 1;"
        )
        replica_row = cur.fetchone()

        # Total rows on replica
        cur.execute("SELECT COUNT(*) FROM events WHERE source = 'primary';")
        replica_count = cur.fetchone()[0]

    conn.close()

    replica_last_id = replica_row[0] if replica_row else None
    replica_last_ts = parse_ts(replica_row[1]) if replica_row else None

    # ---- Calculate RPO ----
    # RPO = gap between last successful write on primary and last row on replica
    if last_write_ts and replica_last_ts:
        rpo_delta = last_write_ts - replica_last_ts
        rpo_seconds = max(rpo_delta.total_seconds(), 0)
    else:
        rpo_seconds = None

    lost_tx = (last_ok_id - replica_last_id) if (last_ok_id and replica_last_id) else 0

    # ---- Calculate RTO ----
    # RTO = time from failure to recovery (service restored on replica)
    if recovery_ts:
        recovery_dt = parse_ts(recovery_ts)
    else:
        # Fallback: use current time (caller should provide recovery_ts)
        recovery_dt = datetime.now(timezone.utc)

    if failure_ts:
        rto_delta = recovery_dt - failure_ts
        rto_seconds = max(rto_delta.total_seconds(), 0)
    else:
        rto_seconds = None

    # ---- Build results ----
    results = {
        "rto_seconds": round(rto_seconds, 3) if rto_seconds is not None else "N/A",
        "rpo_seconds": round(rpo_seconds, 3) if rpo_seconds is not None else "N/A",
        "lost_transactions": lost_tx,
        "details": {
            "total_writes_attempted": log_data.get("total_attempts", 0),
            "total_writes_successful": log_data.get("total_writes", 0),
            "primary_last_write_id": last_ok_id,
            "primary_last_write_ts": str(last_write_ts) if last_write_ts else None,
            "replica_last_id": replica_last_id,
            "replica_last_ts": str(replica_last_ts) if replica_last_ts else None,
            "replica_total_rows": replica_count,
            "failure_ts": str(failure_ts) if failure_ts else None,
            "recovery_ts": str(recovery_dt),
        },
    }
    return results


def print_metrics(results):
    """Pretty-print the metrics report."""
    d = results["details"]
    print()
    print("=" * 65)
    print("  CHAOS & FAILOVER LAB — METRICS REPORT")
    print("=" * 65)
    print()
    print(f"  ┌─ RTO (Recovery Time Objective) ─────────────────────────┐")
    print(f"  │  {results['rto_seconds']} seconds                       ")
    print(f"  │  Failure at:  {d['failure_ts']}                         ")
    print(f"  │  Recovery at: {d['recovery_ts']}                        ")
    print(f"  └─────────────────────────────────────────────────────────┘")
    print()
    print(f"  ┌─ RPO (Recovery Point Objective) ────────────────────────┐")
    print(f"  │  {results['rpo_seconds']} seconds                       ")
    print(f"  │  Last write on primary (id):  {d['primary_last_write_id']}")
    print(f"  │  Last row on replica   (id):  {d['replica_last_id']}    ")
    print(f"  │  Lost transactions:           {results['lost_transactions']}")
    print(f"  └─────────────────────────────────────────────────────────┘")
    print()
    print(f"  Total writes attempted:   {d['total_writes_attempted']}")
    print(f"  Total writes successful:  {d['total_writes_successful']}")
    print(f"  Rows on replica:          {d['replica_total_rows']}")
    print()
    print("=" * 65)
    print()


# =============================================================================
# CLI entry point
# =============================================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compute RTO/RPO metrics")
    parser.add_argument("--log", default=DEFAULT_LOG,
                        help="Path to writer JSON log")
    parser.add_argument("--replica-host", default=DEFAULT_REPLICA_HOST)
    parser.add_argument("--replica-port", type=int, default=DEFAULT_REPLICA_PORT)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--user", default=DEFAULT_USER)
    parser.add_argument("--password", default=DEFAULT_PASSWORD)
    parser.add_argument("--recovery-ts", default=None,
                        help="ISO-8601 timestamp when replica was promoted")
    args = parser.parse_args()

    log_data = load_write_log(args.log)
    results = compute_metrics(
        log_data,
        replica_host=args.replica_host,
        replica_port=args.replica_port,
        dbname=args.db,
        user=args.user,
        password=args.password,
        recovery_ts=args.recovery_ts,
    )
    print_metrics(results)

    # Save results to JSON
    with open("logs/metrics_report.json", "w") as f:
        json.dump(results, f, indent=2, default=str)
    print("  Report saved to logs/metrics_report.json")
