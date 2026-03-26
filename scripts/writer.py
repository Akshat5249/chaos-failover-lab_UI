#!/usr/bin/env python3
"""
=============================================================================
 Writer — Continuous Data Write Simulator
=============================================================================
 This script continuously INSERTs rows into the `events` table on the
 PostgreSQL primary. Each row contains a high-resolution timestamp and a
 monotonically increasing sequence number.

 Features:
   • Configurable write interval (default 200 ms)
   • Logs every write to stdout with ISO-8601 timestamps
   • Saves a structured JSON log to `logs/write_log.json`
   • Gracefully handles primary failure (captures last-write timestamp)
   • Can be used standalone or imported by chaos.py

 Usage:
   python writer.py [--interval 0.2] [--host localhost] [--port 5432]
=============================================================================
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg2
from logger import log_event

# =============================================================================
# Configuration defaults
# =============================================================================
DEFAULT_HOST = "localhost"
DEFAULT_PORT = 5432
DEFAULT_DB = "chaos_lab"
DEFAULT_USER = "postgres"
DEFAULT_PASSWORD = "postgres"
DEFAULT_INTERVAL = 0.2  # seconds between writes


def get_connection(host, port, dbname, user, password):
    """
    Establish a connection to PostgreSQL.
    Retries up to 30 times with 1-second backoff (useful during container startup).
    """
    for attempt in range(1, 31):
        try:
            conn = psycopg2.connect(
                host=host, port=port, dbname=dbname,
                user=user, password=password,
                connect_timeout=5,
            )
            conn.autocommit = True
            return conn
        except psycopg2.OperationalError as e:
            print(f"  [writer] Connection attempt {attempt}/30 failed: {e}")
            time.sleep(1)
    raise RuntimeError("Could not connect to PostgreSQL after 30 attempts")


def ensure_table(conn):
    """Create the events table if it doesn't already exist."""
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id          SERIAL PRIMARY KEY,
                write_ts    TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
                payload     TEXT,
                source      VARCHAR(32) DEFAULT 'primary'
            );
        """)


def run_writer(
    host=DEFAULT_HOST,
    port=DEFAULT_PORT,
    dbname=DEFAULT_DB,
    user=DEFAULT_USER,
    password=DEFAULT_PASSWORD,
    interval=DEFAULT_INTERVAL,
    stop_event=None,
    log_path="logs/write_log.json",
):
    """
    Main write loop.

    Args:
        stop_event: threading.Event — if set, the loop exits gracefully.
        log_path:   Path to a JSON file where all write records are appended.

    Returns:
        dict with summary: total_writes, first_write_ts, last_write_ts,
        failure_ts (if applicable), and the full log list.
    """
    # Ensure log directory exists
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)

    conn = get_connection(host, port, dbname, user, password)
    ensure_table(conn)

    write_log: list = []   # in-memory log of every write
    seq: int = 0           # monotonic sequence counter
    failure_ts: str | None = None
    last_success_ts = None
    last_success_id = None

    print(f"[writer] Connected to {host}:{port}/{dbname}")
    print(f"[writer] Writing every {interval}s — press Ctrl-C to stop\n")

    try:
        while True:
            # Check for external stop signal (used by chaos.py)
            if stop_event and stop_event.is_set():
                print("[writer] Stop signal received.")
                break

            seq += 1
            now = datetime.now(timezone.utc)
            ts_iso = now.isoformat()
            payload = f"event-{seq}"

            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO events (write_ts, payload, source) "
                        "VALUES (%s, %s, 'primary') RETURNING id, write_ts;",
                        (now, payload),
                    )
                    row = cur.fetchone()
                
                if seq == 1:
                    log_event("first_write", ts_iso, row[0])
                
                log_event("write_success", ts_iso, row[0])
                last_success_ts = ts_iso
                last_success_id = row[0]

                record = {
                    "seq": seq,
                    "id": row[0],
                    "write_ts": str(row[1]),
                    "payload": payload,
                    "status": "ok",
                }
                write_log.append(record)
                print(f"  ✓ seq={seq:>5}  id={row[0]:<6}  ts={ts_iso}")

            except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
                # Primary went down — record the failure moment
                failure_ts = datetime.now(timezone.utc).isoformat()
                
                if last_success_ts:
                    log_event("last_primary_write", last_success_ts, last_success_id)
                    
                log_event("write_failure_detected", failure_ts)
                
                record = {
                    "seq": seq,
                    "write_ts": ts_iso,
                    "payload": payload,
                    "status": "FAILED",
                    "error": str(e).strip(),
                }
                write_log.append(record)
                print(f"\n  ✗ WRITE FAILED at {failure_ts}: {e}")
                print("[writer] Primary appears to be down. Stopping writer.")
                break

            time.sleep(interval)

    except KeyboardInterrupt:
        print("\n[writer] Interrupted by user.")

    # ---- Build summary ----
    ok_writes = [r for r in write_log if r["status"] == "ok"]
    summary = {
        "total_writes": len(ok_writes),
        "total_attempts": len(write_log),
        "first_write_ts": ok_writes[0]["write_ts"] if ok_writes else None,
        "last_write_ts": ok_writes[-1]["write_ts"] if ok_writes else None,
        "failure_ts": failure_ts,
        "log": write_log,
    }

    # ---- Persist log to disk ----
    with open(log_path, "w") as f:
        json.dump(summary, f, indent=2, default=str)
    print(f"\n[writer] Log saved to {log_path}")
    print(f"[writer] Total successful writes: {len(ok_writes)}")

    try:
        conn.close()
    except Exception:
        pass

    return summary


# =============================================================================
# CLI entry point
# =============================================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Continuous PostgreSQL writer")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--user", default=DEFAULT_USER)
    parser.add_argument("--password", default=DEFAULT_PASSWORD)
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL,
                        help="Seconds between writes (default 0.2)")
    args = parser.parse_args()

    run_writer(
        host=args.host,
        port=args.port,
        dbname=args.db,
        user=args.user,
        password=args.password,
        interval=args.interval,
    )
