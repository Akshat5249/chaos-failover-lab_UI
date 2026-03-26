import streamlit as st
import pandas as pd
import json
import os
import time
import psycopg2
import subprocess
from datetime import datetime
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

# ==========================================
# Configuration & Setup
# ==========================================
st.set_page_config(
    page_title="Chaos & Failover Dashboard",
    page_icon="🔥",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom Styling for modern aesthetic
st.markdown("""
<style>
.metric-box {
    background-color: #1E1E1E;
    border-radius: 10px;
    padding: 15px;
    margin-bottom: 10px;
    border-left: 5px solid #ff4b4b;
    box-shadow: 0 4px 6px rgba(0,0,0,0.3);
}
.metric-title {
    font-size: 14px;
    color: #aaaaaa;
    text-transform: uppercase;
    font-weight: 600;
}
.metric-value {
    font-size: 28px;
    font-weight: bold;
    color: #ffffff;
}
.status-up { color: #00ff00; font-weight: bold; }
.status-down { color: #ff0000; font-weight: bold; }
.status-sync { color: #ffff00; font-weight: bold; }
</style>
""", unsafe_allow_html=True)

# Paths
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGS_DIR = os.path.join(BASE_DIR, "logs")
EVENTS_LOG_PATH = os.path.join(LOGS_DIR, "events.json")
METRICS_PATH = os.path.join(LOGS_DIR, "metrics.json")

# Ensure logs dir exists
os.makedirs(LOGS_DIR, exist_ok=True)

# Database params
DB_PARAMS = {"dbname": "chaos_lab", "user": "postgres", "password": "postgres"}
PRIMARY_HOST = "localhost"
PRIMARY_PORT = 5432
REPLICA_HOST = "localhost"
REPLICA_PORT = 5433

# ==========================================
# Helper Functions
# ==========================================
def check_db_status(host, port):
    try:
        conn = psycopg2.connect(host=host, port=port, **DB_PARAMS, connect_timeout=1)
        conn.autocommit = True
        return True, conn
    except Exception:
        return False, None

def get_replica_status(conn):
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_is_in_recovery();")
            in_recovery = cur.fetchone()[0]
        return "SYNCING" if in_recovery else "PROMOTED"
    except Exception:
        return "UNKNOWN"

def run_script(script_name, args=None):
    if args is None: args = []
    env = os.environ.copy()
    env["PYTHONPATH"] = os.path.join(BASE_DIR, "scripts")
    cmd = ["python3", os.path.join("scripts", script_name)] + args
    subprocess.Popen(cmd, cwd=BASE_DIR, env=env)

# ==========================================
# Main Layout
# ==========================================
st.title("🔥 Chaos & Failover Dashboard")
st.markdown("Real-time observability based on structured JSON event logging.")

# Layout grids
top_col1, top_col2 = st.columns([1, 2])

# Sidebar Controls
with st.sidebar:
    st.header("⚙️ Controls")
    st.markdown("Run the chaos experiments:")
    
    if st.button("▶️ Start Writer (Warmup)", use_container_width=True):
        run_script("writer.py", ["--interval", "0.2"])
        st.toast("Started Background Writer!")
        
    if st.button("💥 Trigger Chaos (Kill Primary)", use_container_width=True, type="primary"):
        run_script("chaos.py", ["--warmup", "3", "--interval", "0.2"])
        st.toast("Chaos Triggered! Simulating failure in 3s...")
        
    if st.button("📊 Run Metrics Calculator", use_container_width=True):
        run_script("metrics.py")
        st.toast("Running Metrics Calculator!")
        
    st.divider()
    st.caption("Auto-refreshing every 2 seconds...")

# Check Statuses
p_up, p_conn = check_db_status(PRIMARY_HOST, PRIMARY_PORT)
r_up, r_conn = check_db_status(REPLICA_HOST, REPLICA_PORT)

if p_up and p_conn is not None:
    p_conn.close()
    p_status_html = '<span class="status-up">🟢 UP</span>'
else:
    p_status_html = '<span class="status-down">🔴 DOWN</span>'

if r_up and r_conn is not None:
    r_state = get_replica_status(r_conn)
    r_status_html = f'<span class="status-sync">🟡 {r_state}</span>' if r_state == "SYNCING" else '<span class="status-up">🟢 PROMOTED</span>'
    r_conn.close()
else:
    r_status_html = '<span class="status-down">🔴 DOWN</span>'

with top_col1:
    st.subheader("System Status")
    st.markdown(f"""
    <div style="background:#262730; padding: 20px; border-radius: 10px; margin-bottom:10px;">
        <h4 style="margin:0; color:#ddd;">PostgreSQL Primary</h4>
        <p style="margin:5px 0 0 0; font-size: 24px;">{p_status_html} <span style="font-size:14px;color:#888;">(Port {PRIMARY_PORT})</span></p>
    </div>
    
    <div style="background:#262730; padding: 20px; border-radius: 10px;">
        <h4 style="margin:0; color:#ddd;">PostgreSQL Replica</h4>
        <p style="margin:5px 0 0 0; font-size: 24px;">{r_status_html} <span style="font-size:14px;color:#888;">(Port {REPLICA_PORT})</span></p>
    </div>
    """, unsafe_allow_html=True)

with top_col2:
    st.subheader("Recovery Metrics")
    metrics_data = {"rto": "N/A", "rpo": "N/A", "lost": "N/A"}
    if os.path.exists(METRICS_PATH):
        try:
            with open(METRICS_PATH, "r") as f:
                rpt = json.load(f)
                metrics_data["rto"] = f"{rpt.get('rto_seconds', 'N/A')} s"
                metrics_data["rpo"] = f"{rpt.get('rpo_seconds', 'N/A')} s"
                metrics_data["lost"] = str(rpt.get('lost_transactions', 'N/A'))
        except Exception:
            pass
        
    m1, m2, m3 = st.columns(3)
    with m1:
        st.markdown(f"""<div class="metric-box" style="border-left-color: #00d4ff;">
            <div class="metric-title">RTO (Recovery Time)</div>
            <div class="metric-value">{metrics_data['rto']}</div>
        </div>""", unsafe_allow_html=True)
    with m2:
        st.markdown(f"""<div class="metric-box" style="border-left-color: #ffaa00;">
            <div class="metric-title">RPO (Data Loss Window)</div>
            <div class="metric-value">{metrics_data['rpo']}</div>
        </div>""", unsafe_allow_html=True)
    with m3:
        st.markdown(f"""<div class="metric-box" style="border-left-color: #ff4b4b;">
            <div class="metric-title">Lost Transactions</div>
            <div class="metric-value">{metrics_data['lost']}</div>
        </div>""", unsafe_allow_html=True)

st.divider()

# ==========================================
# Timeline & Graph
# ==========================================
col_graph, col_timeline = st.columns([6, 4])

events = []
if os.path.exists(EVENTS_LOG_PATH):
    try:
        with open(EVENTS_LOG_PATH, "r") as f:
            for line in f:
                if line.strip(): 
                    events.append(json.loads(line))
    except Exception:
        pass

with col_timeline:
    st.subheader("Structured Event Timeline")
    if events:
        df_timeline = pd.DataFrame(events)
        df_timeline["timestamp"] = pd.to_datetime(df_timeline["timestamp"], errors="coerce")
        df_timeline = df_timeline.sort_values("timestamp", ascending=False).reset_index(drop=True)
        # Reorder columns
        cols = ["timestamp", "event"]
        if "id" in df_timeline.columns:
            cols.append("id")
        
        # Display as a dataframe table
        st.dataframe(df_timeline[cols].head(25), use_container_width=True, hide_index=True)
    else:
        st.info("No events logged yet.")

with col_graph:
    st.subheader("Write Activity Over Time")
    if events:
        df = pd.DataFrame(events)
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
        
        writes_df = df[df["event"] == "write_success"].copy()
        
        if not writes_df.empty:
            writes_df["second"] = writes_df["timestamp"].dt.floor("S")
            writes_per_sec = writes_df.groupby("second").size()
            
            fig, ax = plt.subplots(figsize=(10, 4.5))
            ax.plot(writes_per_sec.index, writes_per_sec.values, color="#00d4ff", linewidth=2.5, marker='o', markersize=4)
            
            # Highlight Failure Window
            failure_evt = df[df["event"] == "write_failure_detected"]
            recovery_evt = df[df["event"] == "first_write_after_recovery"]
            
            if not failure_evt.empty and not recovery_evt.empty:
                fail_time = failure_evt.iloc[-1]["timestamp"]
                rec_time = recovery_evt.iloc[-1]["timestamp"]
                ax.axvspan(fail_time, rec_time, color='#ff4b4b', alpha=0.3, label="Downtime / Failure Window")
                ax.legend(facecolor='#1E1E1E', edgecolor='white', labelcolor='white')
                
            ax.set_xlabel("Time", color='white')
            ax.set_ylabel("Writes per Second", color='white')
            ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M:%S'))
            ax.grid(True, linestyle='--', alpha=0.3)
            
            # Dark theme
            fig.patch.set_facecolor('#0e1117')
            ax.set_facecolor('#0e1117')
            ax.spines['bottom'].set_color('white')
            ax.spines['top'].set_alpha(0) 
            ax.spines['right'].set_alpha(0)
            ax.spines['left'].set_color('white')
            ax.tick_params(axis='x', colors='white')
            ax.tick_params(axis='y', colors='white')
            
            st.pyplot(fig)
        else:
            st.info("No successful writes logged yet.")
    else:
        st.info("No data available to graph.")

# Auto-refresh loop
time.sleep(2)
st.rerun()
