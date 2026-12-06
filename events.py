"""Tiny publish/subscribe bus feeding the live Server-Sent-Events stream."""
import queue
import threading

import db

_subs = set()
_lock = threading.Lock()


def subscribe():
    q = queue.Queue(maxsize=200)
    with _lock:
        _subs.add(q)
    return q


def unsubscribe(q):
    with _lock:
        _subs.discard(q)


def publish(obj):
    with _lock:
        targets = list(_subs)
    for q in targets:
        try:
            q.put_nowait(obj)
        except queue.Full:
            pass


def log(level, text):
    """Persist an event line and push it to every connected browser."""
    ts = db.add_event(level, text)
    publish({"type": "event", "ts": ts, "level": level, "text": text})


def notify_update():
    publish({"type": "update"})
