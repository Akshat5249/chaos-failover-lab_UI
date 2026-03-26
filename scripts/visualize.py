#!/usr/bin/env python3
"""
=============================================================================
 Visualize — Timeline & Metrics Visualization (Bonus)
=============================================================================
 Generates a timeline chart showing:
   • Write operations over time (green dots = success, red = failed)
   • Failure window (vertical red band)
   • Recovery point (vertical green line)
   • RTO and RPO annotations

 Usage:
   python visualize.py [--log logs/write_log.json] [--report logs/chaos_report.json]
=============================================================================
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

try:
    import matplotlib
    matplotlib.use("Agg")  # Non-interactive backend for server/container use
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    from matplotlib.patches import FancyBboxPatch
except ImportError:
    print("[visualize] matplotlib is not installed. Run: pip install matplotlib")
    sys.exit(1)


def parse_ts(ts_str):
    """Parse various timestamp formats into datetime."""
    if ts_str is None:
        return None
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
    return None


def generate_visualization(log_path="logs/write_log.json",
                           report_path="logs/chaos_report.json",
                           output_path="logs/timeline.png"):
    """Generate the timeline visualization."""

    # ---- Load data ----
    with open(log_path) as f:
        log_data = json.load(f)

    report_data = {}
    if Path(report_path).exists():
        with open(report_path) as f:
            report_data = json.load(f)

    writes = log_data.get("log", [])
    if not writes:
        print("[visualize] No write data found.")
        return

    # ---- Separate successful and failed writes ----
    ok_times = []
    ok_ids = []
    fail_times = []
    fail_ids = []

    for w in writes:
        ts = parse_ts(w.get("write_ts"))
        if ts is None:
            continue
        seq = w.get("seq", 0)
        if w.get("status") == "ok":
            ok_times.append(ts)
            ok_ids.append(seq)
        else:
            fail_times.append(ts)
            fail_ids.append(seq)

    # ---- Key timestamps ----
    failure_ts = parse_ts(report_data.get("failure_ts") or log_data.get("failure_ts"))
    recovery_ts = parse_ts(report_data.get("recovery_ts"))
    metrics = report_data.get("metrics", {})
    rto = metrics.get("rto_seconds", "N/A")
    rpo = metrics.get("rpo_seconds", "N/A")
    lost_tx = metrics.get("lost_transactions", 0)

    # ---- Create the figure ----
    fig, ax = plt.subplots(figsize=(14, 6))
    fig.patch.set_facecolor("#1a1a2e")
    ax.set_facecolor("#16213e")

    # Successful writes (green)
    if ok_times:
        ax.scatter(ok_times, ok_ids, c="#00ff88", s=15, alpha=0.8,
                   label="Successful writes", zorder=3, edgecolors="none")

    # Failed writes (red)
    if fail_times:
        ax.scatter(fail_times, fail_ids, c="#ff4444", s=40, marker="x",
                   linewidths=2, label="Failed writes", zorder=4)

    # Failure line
    if failure_ts:
        ax.axvline(x=failure_ts, color="#ff6b6b", linewidth=2, linestyle="--",
                   label=f"Primary failure", zorder=5)

    # Recovery line
    if recovery_ts:
        ax.axvline(x=recovery_ts, color="#51cf66", linewidth=2, linestyle="--",
                   label=f"Recovery", zorder=5)

    # Failure-to-recovery shaded region (downtime window)
    if failure_ts and recovery_ts:
        ax.axvspan(failure_ts, recovery_ts, alpha=0.15, color="#ff4444",
                   label="Downtime window")

    # ---- Styling ----
    ax.set_xlabel("Time (UTC)", fontsize=12, color="#e0e0e0", labelpad=10)
    ax.set_ylabel("Write Sequence #", fontsize=12, color="#e0e0e0", labelpad=10)
    ax.set_title("Chaos & Failover Lab — Write Timeline",
                 fontsize=16, fontweight="bold", color="#ffffff", pad=15)

    ax.tick_params(colors="#a0a0a0", which="both")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S"))
    fig.autofmt_xdate()

    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#333355")
    ax.spines["bottom"].set_color("#333355")

    ax.grid(True, alpha=0.15, color="#ffffff")

    # ---- Metrics annotation box ----
    metrics_text = (
        f"RTO: {rto}s\n"
        f"RPO: {rpo}s\n"
        f"Lost TX: {lost_tx}"
    )
    props = dict(boxstyle="round,pad=0.5", facecolor="#0f3460", edgecolor="#00ff88",
                 alpha=0.9)
    ax.text(0.02, 0.97, metrics_text, transform=ax.transAxes, fontsize=11,
            verticalalignment="top", color="#ffffff", bbox=props,
            fontfamily="monospace")

    # Legend
    legend = ax.legend(loc="upper right", fontsize=9, framealpha=0.8,
                       facecolor="#16213e", edgecolor="#333355", labelcolor="#e0e0e0")

    # ---- Save ----
    plt.tight_layout()
    plt.savefig(output_path, dpi=150, bbox_inches="tight",
                facecolor=fig.get_facecolor(), edgecolor="none")
    plt.close()

    print(f"  [visualize] Timeline saved to {output_path}")
    return output_path


# =============================================================================
# CLI entry point
# =============================================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Chaos Lab — Visualization")
    parser.add_argument("--log", default="logs/write_log.json")
    parser.add_argument("--report", default="logs/chaos_report.json")
    parser.add_argument("--output", default="logs/timeline.png")
    args = parser.parse_args()

    generate_visualization(args.log, args.report, args.output)
