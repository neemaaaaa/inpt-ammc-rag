"""Diagnostic non destructif de la file d'indexation ; aucun appel réseau."""
from datetime import datetime, timezone
import os


def thresholds():
    """Seuils configurables en minutes sans modifier la base."""
    def minutes(name, default):
        try:
            return max(1, int(os.getenv(name, default)))
        except ValueError:
            return default
    return minutes("JOB_QUEUE_ALERT_MINUTES", 15), minutes("JOB_RUNNING_ALERT_MINUTES", 10)


def health(job, now=None, queue_minutes=15, running_minutes=10):
    now = now or datetime.now(timezone.utc)
    status = job["status"]
    since = job.get("created_at") or now
    if status == "queued":
        since = job.get("finished_at") or since   # attente depuis la dernière tentative
    elif status == "running":
        since = job.get("started_at") or since
    elif job.get("finished_at"):
        now = job["finished_at"]
    age = max(0, int((now - since).total_seconds() // 60))
    if status == "failed":
        return age, "Échec"
    if status == "running":
        heartbeat = job.get("heartbeat_at") or since
        stale = (now - heartbeat).total_seconds() >= running_minutes * 60
        if stale:
            return age, "Sans signe de vie"
        if age >= running_minutes:
            return age, "Traitement long"
    if status == "queued" and age >= queue_minutes:
        return age, "En attente prolongée"
    return age, "Normal"
