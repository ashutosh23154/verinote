import json

from verinote.audit import AuditLog


def test_append_and_verify(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append("system", "INGEST", target="DOC-1")
    log.append("analyst", "OVERRIDE", target="pat.FY2026", before_value="508.80", after_value="509.00",
               reason="test", version=2)
    assert log.verify()
    evs = log.events()
    assert evs[1].prev_hash == evs[0].hash and evs[1].version == 2


def test_tampering_is_detected(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    log.append("system", "INGEST", target="DOC-1")
    log.append("analyst", "OVERRIDE", target="x", before_value="1", after_value="2", reason="r")
    lines = path.read_text().splitlines()
    ev = json.loads(lines[1])
    ev["after_value"] = "3"  # edit history without re-sealing
    lines[1] = json.dumps(ev)
    path.write_text("\n".join(lines) + "\n")
    assert not AuditLog(path).verify()
