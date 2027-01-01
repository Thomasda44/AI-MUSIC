from typing import Dict, Any

TASKS: Dict[str, Dict[str, Any]] = {
    "organize": {
        "running": False, "current": 0, "total": 0, "percent": 0,
        "message": "Prêt", "done": False, "error": None,
    },
    "analyze": {
        "running": False, "current": 0, "total": 0, "percent": 0,
        "message": "Prêt", "done": False, "error": None,
    },
    "playlists": {
        "running": False, "current": 0, "total": 0, "percent": 0,
        "message": "Prêt", "done": False, "error": None,
    },
    "lyrics": {
        "running": False, "current": 0, "total": 0, "percent": 0,
        "message": "Prêt", "done": False, "error": None,
    },
}


def start_task(name: str, total: int, message: str = "Démarrage..."):
    TASKS[name] = {
        "running": True, "current": 0, "total": total, "percent": 0,
        "message": message, "done": False, "error": None,
    }


def update_task(name: str, current: int, total: int, message: str):
    pct = int((current / total) * 100) if total > 0 else 100
    TASKS[name].update({
        "current": current, "total": total,
        "percent": min(100, pct), "message": message,
    })


def finish_task(name: str, message: str, error: str = None):
    TASKS[name].update({
        "running": False,
        "percent": 100 if not error else TASKS[name]["percent"],
        "message": message, "done": True, "error": error,
    })
