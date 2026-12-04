"""
CareBridge AI - Real-time Server-Sent Events (SSE) Pub-Sub Hub
Dispatches live record updates, soft deletions, telemetry, and safety threshold alerts
strictly scoped to the authenticated patient's stream.
"""

import json
import queue
import threading
from datetime import datetime, timezone
from bson import ObjectId

_lock = threading.Lock()
# patient_id (str) -> set of queue.Queue
_patient_subscribers: dict[str, set[queue.Queue]] = {}


def subscribe_patient_stream(patient_id: str) -> queue.Queue:
    """Subscribes an active SSE connection to events for a specific patient."""
    pid = str(patient_id).strip()
    q = queue.Queue(maxsize=100)
    with _lock:
        if pid not in _patient_subscribers:
            _patient_subscribers[pid] = set()
        _patient_subscribers[pid].add(q)
    return q


def unsubscribe_patient_stream(patient_id: str, q: queue.Queue):
    """Unsubscribes an SSE connection upon client disconnect."""
    pid = str(patient_id).strip()
    with _lock:
        if pid in _patient_subscribers:
            _patient_subscribers[pid].discard(q)
            if not _patient_subscribers[pid]:
                del _patient_subscribers[pid]


def broadcast_patient_event(patient_id: str, event_type: str, data: dict):
    """Broadcasts a real-time event to all open connections for this patient."""
    pid = str(patient_id).strip()
    payload = {
        "type": event_type,
        "data": data,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    with _lock:
        subscribers = list(_patient_subscribers.get(pid, []))

    for q in subscribers:
        try:
            q.put_nowait(payload)
        except queue.Full:
            # Drain oldest item if queue is congested
            try:
                q.get_nowait()
                q.put_nowait(payload)
            except Exception:
                pass


def format_sse(event_type: str, data: dict) -> str:
    """Formats payload according to the SSE standard specification."""
    return f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
