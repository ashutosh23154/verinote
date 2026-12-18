"""Task 1: ingest the case package into a vault manifest with provenance.

Each file gets a DocumentRecord: stable doc id, type, tier, owner, confidentiality, SHA-256, ingestion time and,
for changeable market data, the retrieval timestamp printed on the snapshot. Originals are never modified; every
later run re-verifies checksums against the manifest and raises if a file changed.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from .audit import AuditLog
from .models import Confidentiality, DocType, DocumentRecord, SourceTier
from .paths import CONFIG_DIR, case_root

IST = timezone(timedelta(hours=5, minutes=30))
_FOLDER_PREFIX = {"governance": "01", "public_inputs": "02", "internal_inputs": "03", "expected_output": "04"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rules() -> list[dict[str, Any]]:
    return yaml.safe_load((CONFIG_DIR / "sources.yaml").read_text(encoding="utf-8"))["rules"]


def _folder_kind(path: Path, root: Path) -> str | None:
    rel = path.relative_to(root)
    top = rel.parts[0] if len(rel.parts) > 1 else ""
    for kind, prefix in _FOLDER_PREFIX.items():
        if top.startswith(prefix):
            return kind
    return None


def classify(path: Path, root: Path) -> dict[str, Any] | None:
    kind = _folder_kind(path, root)
    name = path.name.lower()
    for rule in _rules():
        if rule["folder"] != kind:
            continue
        if rule.get("suffix") and path.suffix.lower() != rule["suffix"]:
            continue
        if all(k in name for k in rule["keywords"]):
            return rule
    return None


_NSE_PRINT_TS = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{2}),\s*(\d{1,2}):(\d{2})\s*(AM|PM)")
_FILENAME_DATE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")


def retrieval_timestamp(path: Path) -> datetime | None:
    """Time the snapshot was captured, as printed by the browser in the page header (IST)."""
    if path.suffix.lower() != ".pdf":
        return None
    import pymupdf

    with pymupdf.open(path) as doc:
        text = doc[0].get_text() if doc.page_count else ""
    m = _NSE_PRINT_TS.search(text)
    if not m:
        return None
    mo, d, yy, hh, mi, ampm = m.groups()
    hour = int(hh) % 12 + (12 if ampm == "PM" else 0)
    return datetime(2000 + int(yy), int(mo), int(d), hour, int(mi), tzinfo=IST)


def _page_count(path: Path) -> int | None:
    if path.suffix.lower() != ".pdf":
        return None
    import pymupdf

    with pymupdf.open(path) as doc:
        return doc.page_count


def ingest(case_id: str, run_dir: Path, *, actor: str = "system") -> list[DocumentRecord]:
    """Build (or re-verify) the vault manifest for every file in the case package."""
    root = case_root()
    manifest_path = run_dir / "manifest.json"
    previous = {}
    if manifest_path.exists():
        previous = {d["file_name"]: d for d in json.loads(manifest_path.read_text(encoding="utf-8"))["documents"]}
    audit = AuditLog(run_dir / "audit.jsonl")
    docs: list[DocumentRecord] = []

    for path in sorted(p for p in root.rglob("*") if p.is_file() and not p.name.startswith(".")):
        rule = classify(path, root)
        if rule is None:
            audit.append(actor, "INGEST_SKIPPED", target=path.name, reason="no classification rule matched")
            continue
        checksum = sha256_file(path)
        prior = previous.get(path.name)
        if prior and prior["checksum_sha256"] != checksum:
            raise RuntimeError(
                f"{path.name} changed since it was ingested (checksum mismatch). Originals must not change; "
                "start a new case version instead."
            )
        doc_type = DocType(rule["doc_type"])
        m = _FILENAME_DATE.search(path.name)
        rec = DocumentRecord(
            doc_id=f"{doc_type.value.upper()}-{checksum[:8]}",
            file_name=path.name,
            doc_type=doc_type,
            source_tier=SourceTier(rule["tier"]) if rule.get("tier") else None,
            version_or_date=f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None,
            source_owner=rule["owner"],
            confidentiality=Confidentiality(rule["confidentiality"]),
            checksum_sha256=checksum,
            ingested_at=datetime.fromisoformat(prior["ingested_at"]) if prior else datetime.now(UTC),
            retrieval_timestamp=retrieval_timestamp(path) if rule.get("snapshot") else None,
            page_count=_page_count(path),
            ocr_used=bool(rule.get("ocr")),
            redistribution_restricted=bool(rule.get("redistribution_restricted")),
            llm_allowed=bool(rule.get("llm_allowed")),
        )
        docs.append(rec)
        if not prior:
            audit.append(actor, "INGEST", target=rec.doc_id, source_file=rec.file_name,
                         after_value={"sha256": checksum, "type": doc_type.value,
                                      "confidentiality": rec.confidentiality.value})

    run_dir.mkdir(parents=True, exist_ok=True)
    payload = {"case_id": case_id, "package_root": root.name,
               "documents": [d.model_dump(mode="json") for d in docs]}
    manifest_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return docs


def load_manifest(run_dir: Path) -> list[DocumentRecord]:
    data = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    return [DocumentRecord.model_validate(d) for d in data["documents"]]


def document_path(doc: DocumentRecord) -> Path:
    hits = [p for p in case_root().rglob(doc.file_name) if p.is_file()]
    if len(hits) != 1:
        raise FileNotFoundError(f"{doc.file_name}: expected one file in the package, found {len(hits)}")
    return hits[0]
