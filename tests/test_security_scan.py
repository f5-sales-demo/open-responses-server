"""Exercise the scanner-to-CI contract without external services."""

import json
from pathlib import Path
from subprocess import CompletedProcess

import pytest
from packaging.version import Version

from test_tools import security_scan


@pytest.mark.parametrize(
    ("status", "report", "error"),
    [
        (0, None, FileNotFoundError),
        (0, "{", ValueError),
        (2, {"errors": [], "metrics": {"_totals": {"loc": 1}}, "results": []}, ValueError),
        (0, {"errors": [{"reason": "parse error"}], "results": []}, ValueError),
        (
            1,
            {
                "errors": [],
                "metrics": {"_totals": {"loc": 1}},
                "results": [{"test_id": "B101", "filename": "fixture.py", "issue_text": "assert used"}],
            },
            None,
        ),
    ],
)
def test_bandit_report_publication(tmp_path, monkeypatch, status, report, error):
    output = tmp_path / "bandit.json"
    output.write_text("stale", encoding="utf-8")

    def fake_bandit(command, **_kwargs):
        if report is not None:
            Path(command[-1]).write_text(
                report if isinstance(report, str) else json.dumps(report), encoding="utf-8"
            )
        return CompletedProcess(command, status)

    monkeypatch.setattr(security_scan.subprocess, "run", fake_bandit)
    if error:
        with pytest.raises(error):
            security_scan.scan("bandit", output, tmp_path)
        assert not output.exists()
    else:
        assert security_scan.scan("bandit", output, tmp_path) == 0
        assert json.loads(output.read_text(encoding="utf-8")) == report


def test_pylint_configuration_errors_are_distinguished_from_source_findings():
    diagnostic = {"type": "error", "message-id": "E0401", "symbol": "import-error", "message": "import"}
    assert security_scan.check_pylint([diagnostic], 2) == 1
    diagnostic.update({"message-id": "E0015", "symbol": "unrecognized-option"})
    with pytest.raises(ValueError, match="configuration error"):
        security_scan.check_pylint([diagnostic], 2)


def test_audit_requires_complete_inventory_and_preserves_known_findings():
    expected = {("fixture", Version("1.0"))}
    dependency = {"name": "fixture", "version": "1.0", "vulns": [{"id": "advisory"}]}
    assert security_scan.check_audit({"dependencies": [dependency], "fixes": []}, expected) == 1
    with pytest.raises(ValueError, match="inventory differs"):
        security_scan.check_audit({"dependencies": [], "fixes": []}, expected)
    with pytest.raises(ValueError, match="skipped fixture"):
        security_scan.check_audit(
            {"dependencies": [{"name": "fixture", "skip_reason": "unavailable"}], "fixes": []},
            expected,
        )
