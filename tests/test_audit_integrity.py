"""SHA-256 tamper-evident audit seal verification for heliosloop.audit/v1."""

from __future__ import annotations

import copy

from server.audit import seal_audit, verify_audit_integrity


def test_heliosloop_audit_seal_detects_single_field_tamper():
    raw = {
        "schema": "heliosloop.audit/v1",
        "generated_at": "2026-12-30T14:00:00+00:00",
        "verdict": {"grade": "A", "outcome": "SUCCESS"},
    }
    sealed = seal_audit(raw)
    assert sealed["integrity"]["algorithm"] == "SHA-256"
    assert len(sealed["integrity"]["canonicalSha256"]) == 64
    assert verify_audit_integrity(sealed) is True

    tampered = copy.deepcopy(sealed)
    tampered["verdict"]["grade"] = "S"
    assert verify_audit_integrity(tampered) is False
    assert verify_audit_integrity(raw) is False
