import json
import os
from datetime import datetime, timezone

def log_event(event_name, timestamp=None, event_id=None):
    os.makedirs("logs", exist_ok=True)
    if timestamp is None:
        timestamp = datetime.now(timezone.utc).isoformat()
        
    record = {
        "timestamp": timestamp,
        "event": event_name,
    }
    if event_id is not None:
        record["id"] = event_id
        
    with open("logs/events.json", "a") as f:
        f.write(json.dumps(record) + "\n")

def clear_events():
    os.makedirs("logs", exist_ok=True)
    with open("logs/events.json", "w") as f:
        pass
