"""Tests for the patched artefacts in scripts/sync_upstream.py."""

import hashlib
import importlib.util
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


def test_patched_artifacts_exist():
    state = sync_upstream.load_state()
    for patch in state.get("artifact_patches", []):
        upstream_dir = next(d for d in state["artifacts"] if patch["path"].startswith(d + "/"))
        relative = patch["path"][len(upstream_dir) + 1:]
        assert (sync_upstream.ROOT / state["artifacts"][upstream_dir] / relative).is_file()
