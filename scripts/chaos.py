#!/usr/bin/env python3
"""
=============================================================================
 Chaos Orchestrator — End-to-End Failure & Failover Automation
=============================================================================
 This script fully automates the chaos experiment:

   1. Starts writing data to the primary (background thread)
   2. Waits a configurable "warm-up" period
   3. Kills the primary container (simulates catastrophic failure)
   4. Records the exact failure timestamp
   5. Promotes the replica to primary
   6. Verifies the new primary accepts writes
   7. Computes and prints RTO & RPO metrics
   8. (Bonus) Generates a timeline visualization

 Prerequisites:
   - Docker Compose stack must be running: `docker compose up -d`
   - Python packages: pip install -r requirements.txt

 Usage:
   python chaos.py [--warmup 10] [--interval 0.2] [--primary-container pg_primary]
=============================================================================
"""

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg2

# Import our local modules
from writer import run_writer, get_connection
from metrics import compute_metrics, print_metrics


# =============================================================================
# Defaults
# =============================================================================
DEFAULT_WARMUP = 10         # seconds of writing before we kill the primary
DEFAULT_INTERVAL = 0.2      # write interval in seconds
DEFAULT_PRIMARY_CONTAINER = "pg_primary"
DEFAULT_REPLICA_CONTAINER = "pg_replica"

PRIMARY_HOST = "localhost"
PRIMARY_PORT = 5432
REPLICA_HOST = "localhost"
REPLICA_PORT = 5433
DB_NAME = "chaos_lab"
DB_USER = "postgres"
DB_PASS = "postgres"


def banner(msg):
    """Print a prominent banner message."""
    width = 65
    print("\n" + "=" * width)
    print(f"  {msg}")
    print("=" * width + "\n")


def docker_exec(container, cmd):
    """Run a command inside a Docker container and return stdout."""
    full_cmd = ["docker", "exec", container] + cmd
    result = subprocess.run(full_cmd, capture_output=True, text=True, timeout=30)
    return result.stdout.strip(), result.stderr.strip(), result.returncode


def docker_stop(container):
    """Stop a Docker container (simulates catastrophic failure)."""
    print(f"  [chaos] Stopping container '{container}'...")
    result = subprocess.run(
        ["docker", "stop", "--time=0", container],
        capture_output=True, text=True, timeout=30,
    )
    if result.returncode == 0:
        print(f"  [chaos] Container '{container}' stopped.")
    else:
        print(f"  [chaos] Warning: {result.stderr.strip()}")


def promote_replica(container):
    """
    Promote the replica to a standalone primary.
    Uses pg_ctl promote inside the container.
    """
    print(f"  [chaos] Promoting replica '{container}' to primary...")

    # pg_ctl promote must run as the postgres user
    stdout, stderr, rc = docker_exec(
        container,
        ["su", "postgres", "-c", "pg_ctl promote -D /var/lib/postgresql/data"],
    )
    if rc == 0:
        print(f"  [chaos] Promotion successful: {stdout}")
    else:
        # Try alternative approach
        stdout, stderr, rc = docker_exec(
            container,
            ["pg_ctl", "promote", "-D", "/var/lib/postgresql/data"],
        )
        if rc == 0:
            print(f"  [chaos] Promotion successful: {stdout}")
        else:
            print(f"  [chaos] Promotion output: {stdout} {stderr}")

    # Wait for the replica to exit recovery mode
    print("  [chaos] Waiting for replica to exit recovery mode...")
    for attempt in range(1, 31):
        try:
            conn = get_connection(REPLICA_HOST, REPLICA_PORT, DB_NAME, DB_USER, DB_PASS)
            with conn.cursor() as cur:
                cur.execute("SELECT pg_is_in_recovery();")
                in_recovery = cur.fetchone()[0]
            conn.close()
            if not in_recovery:
                print(f"  [chaos] Replica is now a standalone primary (attempt {attempt}).")
                return True
        except Exception:
            pass
        time.sleep(1)

    print("  [chaos] WARNING: Replica may still be in recovery mode.")
    return False


def verify_new_primary():
    """Verify the newly promoted replica accepts write operations."""
    print("  [chaos] Verifying new primary accepts writes...")
    try:
        conn = get_connection(REPLICA_HOST, REPLICA_PORT, DB_NAME, DB_USER, DB_PASS)
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO events (write_ts, payload, source) "
                "VALUES (NOW(), 'failover-verification', 'new_primary') "
                "RETURNING id;"
            )
            row_id = cur.fetchone()[0]
        conn.close()
        print(f"  [chaos] ✓ Write successful on new primary (id={row_id})")
        return True
    except Exception as e:
        print(f"  [chaos] ✗ Write failed on new primary: {e}")
        return False


def check_replication_status():
    """Check the replication status on the primary before chaos."""
    try:
        conn = get_connection(PRIMARY_HOST, PRIMARY_PORT, DB_NAME, DB_USER, DB_PASS)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT client_addr, state, sent_lsn, write_lsn, flush_lsn, replay_lsn "
                "FROM pg_stat_replication;"
            )
            rows = cur.fetchall()
        conn.close()

        if rows:
            print("  [monitor] Replication status:")
            for row in rows:
                print(f"    client={row[0]}  state={row[1]}  "
                      f"sent={row[2]}  write={row[3]}  flush={row[4]}  replay={row[5]}")
        else:
            print("  [monitor] No active replication connections found.")
        return rows
    except Exception as e:
        print(f"  [monitor] Could not check replication: {e}")
        return []


# =============================================================================
# Main chaos orchestration
# =============================================================================
def run_chaos(warmup, interval, primary_container, replica_container):
    """Execute the full chaos experiment."""

    Path("logs").mkdir(exist_ok=True)

    # ------------------------------------------------------------------
    # STEP 1: Pre-flight checks
    # ------------------------------------------------------------------
    banner("STEP 1 — PRE-FLIGHT CHECKS")

    print("  [chaos] Verifying primary is accepting connections...")
    try:
        conn = get_connection(PRIMARY_HOST, PRIMARY_PORT, DB_NAME, DB_USER, DB_PASS)
        conn.close()
        print("  [chaos] ✓ Primary is online.")
    except Exception as e:
        print(f"  [chaos] ✗ Cannot reach primary: {e}")
        print("  [chaos] Make sure 'docker compose up -d' is running.")
        sys.exit(1)

    print("  [chaos] Verifying replica is in recovery mode...")
    try:
        conn = get_connection(REPLICA_HOST, REPLICA_PORT, DB_NAME, DB_USER, DB_PASS)
        with conn.cursor() as cur:
            cur.execute("SELECT pg_is_in_recovery();")
            in_recovery = cur.fetchone()[0]
        conn.close()
        if in_recovery:
            print("  [chaos] ✓ Replica is in standby/recovery mode.")
        else:
            print("  [chaos] ⚠ Replica is NOT in recovery mode — may already be promoted.")
    except Exception as e:
        print(f"  [chaos] ✗ Cannot reach replica: {e}")
        sys.exit(1)

    check_replication_status()

    # ------------------------------------------------------------------
    # STEP 2: Start continuous writes (background thread)
    # ------------------------------------------------------------------
    banner(f"STEP 2 — STARTING WRITER (warm-up {warmup}s)")

    stop_event = threading.Event()
    writer_result = {}

    def writer_thread():
        result = run_writer(
            host=PRIMARY_HOST,
            port=PRIMARY_PORT,
            dbname=DB_NAME,
            user=DB_USER,
            password=DB_PASS,
            interval=interval,
            stop_event=stop_event,
            log_path="logs/write_log.json",
        )
        writer_result.update(result)

    t = threading.Thread(target=writer_thread, daemon=True)
    t.start()

    # Let writes accumulate for the warm-up period
    print(f"  [chaos] Writer is running. Waiting {warmup}s before injecting failure...\n")
    time.sleep(warmup)

    # ------------------------------------------------------------------
    # STEP 3: Inject failure — kill the primary
    # ------------------------------------------------------------------
    banner("STEP 3 — INJECTING FAILURE (stopping primary)")

    failure_ts = datetime.now(timezone.utc)
    docker_stop(primary_container)
    print(f"  [chaos] Primary killed at {failure_ts.isoformat()}")

    # Wait for the writer thread to detect the failure and exit
    print("  [chaos] Waiting for writer to detect failure...")
    t.join(timeout=15)
    if t.is_alive():
        stop_event.set()
        t.join(timeout=5)

    # ------------------------------------------------------------------
    # STEP 4: Promote replica
    # ------------------------------------------------------------------
    banner("STEP 4 — PROMOTING REPLICA")

    promote_replica(replica_container)
    recovery_ts = datetime.now(timezone.utc)
    print(f"  [chaos] Recovery timestamp: {recovery_ts.isoformat()}")

    # ------------------------------------------------------------------
    # STEP 5: Verify new primary
    # ------------------------------------------------------------------
    banner("STEP 5 — VERIFYING NEW PRIMARY")

    write_ok = verify_new_primary()
    if write_ok:
        recovery_ts = datetime.now(timezone.utc)  # update to actual write time

    # ------------------------------------------------------------------
    # STEP 6: Calculate metrics
    # ------------------------------------------------------------------
    banner("STEP 6 — CALCULATING METRICS")

    # Load the log written by the writer thread
    with open("logs/write_log.json") as f:
        log_data = json.load(f)

    # Override failure_ts if the writer didn't capture it
    if not log_data.get("failure_ts"):
        log_data["failure_ts"] = failure_ts.isoformat()
        with open("logs/write_log.json", "w") as f:
            json.dump(log_data, f, indent=2, default=str)

    results = compute_metrics(
        log_data,
        replica_host=REPLICA_HOST,
        replica_port=REPLICA_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASS,
        recovery_ts=recovery_ts.isoformat(),
    )
    print_metrics(results)

    # Save full report
    report = {
        "experiment_ts": datetime.now(timezone.utc).isoformat(),
        "warmup_seconds": warmup,
        "write_interval": interval,
        "failure_ts": failure_ts.isoformat(),
        "recovery_ts": recovery_ts.isoformat(),
        "metrics": results,
    }
    report_path = "logs/chaos_report.json"
    with open(report_path, "w") as f:
        json.dump(report, f, indent=2, default=str)
    print(f"  Full report saved to {report_path}")

    # ------------------------------------------------------------------
    # STEP 7 (Bonus): Generate visualization
    # ------------------------------------------------------------------
    try:
        from visualize import generate_visualization
        banner("STEP 7 (BONUS) — GENERATING VISUALIZATION")
        generate_visualization("logs/write_log.json", "logs/chaos_report.json")
    except ImportError:
        print("\n  [chaos] Skipping visualization (matplotlib not installed).")
    except Exception as e:
        print(f"\n  [chaos] Visualization error: {e}")

    banner("EXPERIMENT COMPLETE")
    print("  Files generated:")
    print("    • logs/write_log.json      — full write log")
    print("    • logs/metrics_report.json  — RTO/RPO metrics")
    print("    • logs/chaos_report.json    — full experiment report")
    print("    • logs/timeline.png         — timeline visualization (if available)")
    print()

    return report


# =============================================================================
# CLI entry point
# =============================================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Chaos & Failover Orchestrator")
    parser.add_argument("--warmup", type=int, default=DEFAULT_WARMUP,
                        help="Seconds of writing before killing primary (default 10)")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL,
                        help="Write interval in seconds (default 0.2)")
    parser.add_argument("--primary-container", default=DEFAULT_PRIMARY_CONTAINER)
    parser.add_argument("--replica-container", default=DEFAULT_REPLICA_CONTAINER)
    args = parser.parse_args()

    run_chaos(
        warmup=args.warmup,
        interval=args.interval,
        primary_container=args.primary_container,
        replica_container=args.replica_container,
    )
