"""Append-only, hash-chained audit log stored as JSON Lines."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import AuditEvent, verify_chain


class AuditLog:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def events(self) -> list[AuditEvent]:
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as fh:
            return [AuditEvent.model_validate_json(line) for line in fh if line.strip()]

    def _last(self) -> AuditEvent | None:
        evs = self.events()
        return evs[-1] if evs else None

    def append(self, actor: str, action: str, *, version: int | None = None, **fields: Any) -> AuditEvent:
        last = self._last()
        ev = AuditEvent(
            actor=actor,
            action=action,
            version=version if version is not None else (last.version if last else 1),
            prev_hash=last.hash if last and last.hash else "0" * 64,
            **fields,
        ).seal()
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev.model_dump(mode="json"), ensure_ascii=False) + "\n")
        return ev

    def verify(self) -> bool:
        return verify_chain(self.events())
