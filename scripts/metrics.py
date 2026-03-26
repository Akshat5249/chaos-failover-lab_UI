#!/usr/bin/env python3
import json
import psycopg2
import argparse
from datetime import datetime, timezone
import os

from logger import log_event

# Configuration
DEFAULT_REPLICA_HOST = "localhost"
DEFAULT_REPLICA_PORT = 5433
DEFAULT_DB = "chaos_lab"
DEFAULT_USER = "postgres"
DEFAULT_PASSWORD = "postgres"
DEFAULT_EVENTS_LOG = "logs/events.json"

def get_connection(host, port, dbname, user, password):
    for _ in range(10):
        try:
            conn = psycopg2.connect(
                host=host, port=port, dbname=dbname,
                user=user, password=password, connect_timeout=5
            )
            conn.autocommit = True
            return conn
        except psycopg2.OperationalError:
            import time; time.sleep(1)
    raise RuntimeError("Cannot connect to replica")

def parse_ts(ts_str):
    if not ts_str: return None
    try:
        # Handles typical ISO formats
        dt = datetime.fromisoformat(str(ts_str).replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None

def compute_metrics(replica_host, replica_port, dbname, user, password):
    # 1. Query replica for its last primary write
    try:
        conn = get_connection(replica_host, replica_port, dbname, user, password)
        with conn.cursor() as cur:
            cur.execute("SELECT id, write_ts FROM events WHERE source = 'primary' ORDER BY id DESC LIMIT 1;")
            replica_row = cur.fetchone()
        conn.close()
        
        if replica_row:
            # log_event expects string timestamp 
            log_event("last_replica_write", str(replica_row[1]), replica_row[0])
    except Exception as e:
        print(f"Error querying replica: {e}")

    # 2. Read all events
    events = []
    if os.path.exists(DEFAULT_EVENTS_LOG):
        with open(DEFAULT_EVENTS_LOG, "r") as f:
            for line in f:
                if line.strip():
                    try:
                        events.append(json.loads(line))
                    except:
                        pass

    first_write_after_recovery = None
    write_failure_detected = None
    last_primary_write = None
    last_replica_write = None

    timeline = []
    for ev in events:
        evt_name = ev.get("event")
        ts = ev.get("timestamp")
        row_id = ev.get("id")
        
        # Build timeline
        timeline.append({"time": ts, "event": evt_name, "id": row_id})

        if evt_name == "first_write_after_recovery":
            first_write_after_recovery = ev
        elif evt_name == "write_failure_detected":
            write_failure_detected = ev
        elif evt_name == "last_primary_write":
            last_primary_write = ev
        elif evt_name == "last_replica_write":
            last_replica_write = ev

    # 3. Compute RTO
    rto_seconds = None
    if first_write_after_recovery and write_failure_detected:
        t1 = parse_ts(first_write_after_recovery["timestamp"])
        t2 = parse_ts(write_failure_detected["timestamp"])
        if t1 and t2:
            rto_seconds = max((t1 - t2).total_seconds(), 0)

    # 4. Compute RPO and Lost Transactions
    rpo_seconds = None
    lost_tx = 0
    last_primary_id = None
    last_replica_id = None
    
    if last_primary_write and last_replica_write:
        t1 = parse_ts(last_primary_write["timestamp"])
        t2 = parse_ts(last_replica_write["timestamp"])
        if t1 and t2:
            rpo_seconds = max((t1 - t2).total_seconds(), 0)
            
        last_primary_id = last_primary_write.get("id", 0)
        last_replica_id = last_replica_write.get("id", 0)
        if last_primary_id is not None and last_replica_id is not None:
            lost_tx = max(last_primary_id - last_replica_id, 0)

    # 5. Output
    results = {
        "rto_seconds": round(rto_seconds, 3) if rto_seconds is not None else "N/A",
        "rpo_seconds": round(rpo_seconds, 3) if rpo_seconds is not None else "N/A",
        "lost_transactions": lost_tx,
        "last_primary_id": last_primary_id,
        "last_replica_id": last_replica_id,
        "timeline": timeline
    }
    
    with open("logs/metrics.json", "w") as f:
        json.dump(results, f, indent=2)
        
    print(f"\\n[metrics] Computed Metrics:")
    print(f"  RTO: {results['rto_seconds']} s")
    print(f"  RPO: {results['rpo_seconds']} s")
    print(f"  Lost Transactions: {lost_tx}")
    
    return results

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compute RTO/RPO from structured events")
    parser.add_argument("--replica-host", default=DEFAULT_REPLICA_HOST)
    parser.add_argument("--replica-port", type=int, default=DEFAULT_REPLICA_PORT)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--user", default=DEFAULT_USER)
    parser.add_argument("--password", default=DEFAULT_PASSWORD)
    args = parser.parse_args()
    
    compute_metrics(args.replica_host, args.replica_port, args.db, args.user, args.password)
