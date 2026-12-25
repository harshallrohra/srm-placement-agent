"""A live log of what the agent is doing, shown on the dashboard as it happens."""
from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path


class LiveFeed:
    def __init__(self, path: Path):
        self.path, self._lock = path, threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def add(self, message: str) -> None:
        with self._lock, self.path.open("a") as f:
            f.write(json.dumps({"ts": datetime.now().strftime("%H:%M:%S"), "msg": message}) + "\n")

    def read(self, since: int = 0) -> list[dict]:
        if not self.path.exists():
            return []
        lines = self.path.read_text().splitlines()
        return [dict(json.loads(l), n=i) for i, l in enumerate(lines) if i >= since]
