"""Append-only JSONL audit log."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from ..config import settings


def audit(event: str, **fields: Any) -> None:
    path = settings().audit_log_path
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": event,
        **fields,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
