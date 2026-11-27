"""Read-only process inspection helpers for Boostly."""
import psutil


def get_process_snapshot(limit=60):
    """Return a lightweight snapshot of processes, sorted by memory use.

    Process data is read-only: this module never terminates or modifies apps.
    """
    rows = []
    for proc in psutil.process_iter(["pid", "name", "username", "memory_info", "status"]):
        try:
            info = proc.info
            memory = info.get("memory_info")
            rows.append({
                "pid": info.get("pid") or 0,
                "name": info.get("name") or "Unknown",
                "username": info.get("username") or "—",
                "memory": memory.rss if memory else 0,
                "status": info.get("status") or "—",
                "cpu": proc.cpu_percent(interval=None),
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    rows.sort(key=lambda item: item["memory"], reverse=True)
    return rows[:limit]


def mb(value):
    return f"{value / (1024 ** 2):.1f} MB"
