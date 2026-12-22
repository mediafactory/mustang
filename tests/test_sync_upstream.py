"""Tests for the patched artefacts and the watched official rules in scripts/sync_upstream.py."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "sync_upstream.py"
spec = importlib.util.spec_from_file_location("sync_upstream", SCRIPT)
sync_upstream = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync_upstream)

FAULTY, FIXED, NEWER = b"faulty", b"fixed", b"newer"


@pytest.mark.parametrize("upstream_content, expected, still_needed", [
    (FAULTY, FIXED, True),  # not fixed upstream yet: keep our version
    (FIXED, FIXED, False),  # upstream took over the same fix
    (NEWER, NEWER, False),  # upstream changed the file: take its version
    (None, None, False),  # removed upstream
])
def test_patched_artifact(tmp_path, upstream_content, expected, still_needed):
    source, local = tmp_path / "source", tmp_path / "local"
    for directory in (source / "up", local):
        directory.mkdir(parents=True)
    (source / "up" / "other.xslt").write_bytes(b"new")
    (local / "other.xslt").write_bytes(b"old")
    (local / "rules.xslt").write_bytes(FIXED)
    if upstream_content is not None:
        (source / "up" / "rules.xslt").write_bytes(upstream_content)
    patch = {"path": "up/rules.xslt", "replaces_sha256": hashlib.sha256(FAULTY).hexdigest(), "reason": "test"}

    results = {"up": sync_upstream.compare_dirs(source / "up", local)}
    kept, obsolete = sync_upstream.apply_patches({"artifact_patches": [patch]}, source, results)
    sync_upstream.mirror_dir(source / "up", local, results["up"])

    assert (kept, obsolete) == (([patch], []) if still_needed else ([], [patch]))
    rules = local / "rules.xslt"
    assert (rules.read_bytes() if rules.exists() else None) == expected
    assert (local / "other.xslt").read_bytes() == b"new"  # everything else is still mirrored


def test_configured_artifacts_exist():
    state = sync_upstream.load_state()
    paths = [p["path"] for p in state["artifact_patches"]] + [r["used_as"] for r in state["rule_sources"]]
    assert paths
    for path in paths:
        assert sync_upstream.local_artifact(state, path).is_file()


OFFICIAL = b"<!--Schematron version 2.0 - Last update: 2027-01-01-->"
USED = b"<!--Schematron version 1.0 - Last update: 2026-01-01-->"


@pytest.fixture
def rule_state(tmp_path, monkeypatch):
    """One watched rule file with the commits c3 (newest), c2 and c1."""
    monkeypatch.setattr(sync_upstream, "ROOT", tmp_path)
    monkeypatch.setattr(sync_upstream, "REPORT_FILE", tmp_path / "SYNC_REPORT.md")
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "rules.xslt").write_bytes(USED)
    history = [{"sha": sha * 20, "commit": {"committer": {"date": "2027-01-01T00:00:00Z"}, "message": message}}
               for sha, message in (("c3", "fixes #12 for @someone\n\nmore"), ("c2", "second"), ("c1", "first"))]

    def request(url):
        if url.startswith("https://api.github.com/repos/official/rules/commits?sha=main&path=x/rules.xslt"):
            return json.dumps(history).encode()
        assert url == "https://raw.githubusercontent.com/official/rules/%s/x/rules.xslt" % ("c3" * 20)
        return OFFICIAL

    monkeypatch.setattr(sync_upstream, "_request", request)
    return {
        "repository": "mustang/repo", "commit": "a" * 40, "artifacts": {"up": "local"}, "java_to_python": {},
        "rule_sources": [{"repository": "official/rules", "branch": "main", "path": "x/rules.xslt",
                          "used_as": "up/rules.xslt", "seen_commit": "c1" * 20}],
    }


def report_of(state, updates, sha="a" * 40):
    return sync_upstream.write_report(state, {"sha": sha, "date": "2027-01-01"}, {}, [], [], checked_only=True,
                                      rule_updates=updates)


def test_new_official_rules_are_reported(rule_state):
    updates = sync_upstream.check_rule_sources(rule_state)
    assert [c["sha"][:2] for c in updates[0]["commits"]] == ["c3", "c2"]
    assert not updates[0]["identical"]

    report = report_of(rule_state, updates)
    assert report.startswith("# New commits in the official rules\n")
    assert "Schematron version 2.0" in report and "Schematron version 1.0" in report
    assert "`fixes #12 for @someone`" in report  # as code: no notifications, no references
    assert report_of(rule_state, updates, "b" * 40).startswith(
        "# Sync with mustangproject bbbbbbb, New commits in the official rules\n")


def test_official_rules_already_in_use(rule_state, tmp_path):
    (tmp_path / "local" / "rules.xslt").write_bytes(OFFICIAL)
    assert sync_upstream.check_rule_sources(rule_state)[0]["identical"]


def test_no_new_official_rules(rule_state):
    rule_state["rule_sources"][0]["seen_commit"] = "c3" * 20
    assert sync_upstream.check_rule_sources(rule_state) == []
    assert report_of(rule_state, [], "b" * 40).startswith("# Sync with mustangproject bbbbbbb\n")
