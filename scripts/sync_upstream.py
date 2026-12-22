#!/usr/bin/env python3
"""Bring upstream changes of the Mustang project into the Python port.

What it does:

1. Resolves the upstream commit (default: the tip of the tracked branch).
2. Downloads that commit as tarball from GitHub (only the needed paths are extracted).
3. Copies the validation artefacts (XML schemas, Schematron XSLTs) and the test
   resources 1:1 into the port; files removed upstream are removed here as well.
   Exception: a file listed in ``artifact_patches`` (upstream.json) is kept as long as
   upstream still has the faulty version it replaces (``replaces_sha256``). As soon as
   upstream changes the file, the upstream version is taken and the entry is dropped.
4. Compares the Java sources the port is based on (reference copies in
   ``upstream/java``) with the new commit and writes a unified diff plus a report
   naming the affected Python modules (``upstream/SYNC_REPORT.md``,
   ``upstream/pending.diff``). New Java files in the validator package are listed too.
5. Looks for new versions of the official rule files Mustang takes over with a delay
   (``rule_sources`` in upstream.json). They are only reported, never copied: a fix can
   be taken over ahead of Mustang with an entry in ``artifact_patches``.
6. Updates ``upstream/upstream.json`` and the reference copies.

Java code changes are *not* ported automatically: after a sync with code changes the
status is ``port-pending``. Port the diff, run the tests, then call
``sync_upstream.py --mark-ported`` which sets ``UPSTREAM_COMMIT`` in the package.

Usage::

    python scripts/sync_upstream.py --check        # only report (exit code 10 if upstream changed)
    python scripts/sync_upstream.py                # sync to the branch tip
    python scripts/sync_upstream.py --ref <sha>    # sync to a given commit or tag
    python scripts/sync_upstream.py --mark-ported  # after porting the Java changes

Only the standard library is used. Set GITHUB_TOKEN to avoid API rate limits.
"""

from __future__ import annotations

import argparse
import difflib
import filecmp
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UPSTREAM_DIR = ROOT / "upstream"
STATE_FILE = UPSTREAM_DIR / "upstream.json"
JAVA_REF_DIR = UPSTREAM_DIR / "java"
REPORT_FILE = UPSTREAM_DIR / "SYNC_REPORT.md"
DIFF_FILE = UPSTREAM_DIR / "pending.diff"
INIT_FILE = ROOT / "src" / "mustang_validator" / "__init__.py"

EXIT_UPSTREAM_CHANGED = 10


def _request(url: str) -> bytes:
    headers = {"User-Agent": "mustang-validator-sync", "Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = "Bearer " + token
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=300) as response:
        return response.read()


def resolve_commit(repo: str, ref: str) -> dict:
    data = json.loads(_request("https://api.github.com/repos/%s/commits/%s" % (repo, ref)))
    return {"sha": data["sha"], "date": data["commit"]["committer"]["date"]}


def load_state() -> dict:
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def wanted_prefixes(state: dict) -> list:
    prefixes = list(state["artifacts"].keys()) + list(state["watched_java_dirs"]) + list(state["java_to_python"].keys())
    prefixes.append("library/pom.xml")
    prefixes.append("pom.xml")
    return prefixes


def download(repo: str, sha: str, state: dict, target: Path) -> Path:
    """Download the commit and extract the needed paths below ``target``; returns the source root."""
    data = _request("https://codeload.github.com/%s/tar.gz/%s" % (repo, sha))
    prefixes = wanted_prefixes(state)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        top = None
        for member in tar:
            name = member.name
            if top is None:
                top = name.split("/", 1)[0]
            if not name.startswith(top + "/"):
                continue
            relative = name[len(top) + 1:]
            if not relative or not any(relative == p or relative.startswith(p.rstrip("/") + "/") for p in prefixes):
                continue
            if not (member.isfile() or member.isdir()):
                continue  # no links or devices
            parts = Path(relative).parts
            if Path(relative).is_absolute() or ".." in parts:
                raise RuntimeError("unsafe path in archive: %s" % name)
            destination = target / relative
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as source, open(destination, "wb") as out:
                shutil.copyfileobj(source, out)
    return target


def list_files(directory: Path) -> set:
    if not directory.exists():
        return set()
    return {p.relative_to(directory).as_posix() for p in directory.rglob("*") if p.is_file()}


def compare_dirs(new: Path, current: Path) -> dict:
    new_files, current_files = list_files(new), list_files(current)
    changed = sorted(f for f in new_files & current_files if not filecmp.cmp(new / f, current / f, shallow=False))
    return {
        "added": sorted(new_files - current_files),
        "removed": sorted(current_files - new_files),
        "changed": changed,
    }


def apply_patches(state: dict, source: Path, artifact_results: dict) -> tuple:
    """Take the patched artefacts that are still needed out of the changes to be mirrored.

    Returns the kept and the obsolete entries of ``artifact_patches``."""
    kept, obsolete = [], []
    for patch in state.get("artifact_patches", []):
        upstream_file = source / patch["path"]
        if (upstream_file.is_file()
                and hashlib.sha256(upstream_file.read_bytes()).hexdigest() == patch["replaces_sha256"]):
            kept.append(patch)
            for upstream_path, result in artifact_results.items():
                prefix = upstream_path.rstrip("/") + "/"
                if patch["path"].startswith(prefix):
                    result["changed"] = [f for f in result["changed"] if prefix + f != patch["path"]]
        else:
            obsolete.append(patch)
    return kept, obsolete


def local_artifact(state: dict, upstream_path: str) -> Path:
    """The file in the port that belongs to a path below one of the ``artifacts`` directories."""
    for upstream_dir, local_dir in state["artifacts"].items():
        prefix = upstream_dir.rstrip("/") + "/"
        if upstream_path.startswith(prefix):
            return ROOT / local_dir / upstream_path[len(prefix):]
    raise ValueError("not an artifact: %s" % upstream_path)


def rule_version(content: bytes) -> str:
    match = re.search(rb"<!--\s*(Schematron version .*?)\s*-->", content[:5000])
    return match.group(1).decode("utf-8", errors="replace") if match else "unknown version"


def check_rule_sources(state: dict) -> list:
    """The ``rule_sources`` with commits newer than ``seen_commit``."""
    updates = []
    for source in state.get("rule_sources", []):
        history = json.loads(_request("https://api.github.com/repos/%s/commits?sha=%s&path=%s&per_page=50"
                                      % (source["repository"], source["branch"], source["path"])))
        if not history:
            raise RuntimeError("no commits found for %s in %s, was the file moved?"
                               % (source["path"], source["repository"]))
        commits = []
        for entry in history:
            if entry["sha"] == source["seen_commit"]:
                break
            commits.append({"sha": entry["sha"], "date": entry["commit"]["committer"]["date"][:10],
                            "title": (entry["commit"]["message"].splitlines() or [""])[0]})
        if not commits:
            continue
        official = _request("https://raw.githubusercontent.com/%s/%s/%s"
                            % (source["repository"], commits[0]["sha"], source["path"]))
        used = local_artifact(state, source["used_as"]).read_bytes()
        updates.append({"source": source, "commits": commits, "identical": official == used,
                        "official_version": rule_version(official), "used_version": rule_version(used)})
    return updates


def _code(text: str) -> str:
    """Third party text as inline code, so that GitHub does not turn @names and #123 into
    notifications and references when the report becomes the text of a pull request."""
    return "`%s`" % text.replace("`", "'")


def mirror_dir(new: Path, current: Path, result: dict) -> None:
    for f in result["removed"]:
        (current / f).unlink()
    for f in result["added"] + result["changed"]:
        (current / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(new / f, current / f)
    # remove directories that became empty
    for directory in sorted((p for p in current.rglob("*") if p.is_dir()), reverse=True):
        if not any(directory.iterdir()):
            directory.rmdir()


def java_diff(state: dict, source: Path) -> tuple:
    """Unified diff of the tracked Java files, list of changed tracked files and new untracked files."""
    diff_text = []
    changed = []
    for path in sorted(state["java_to_python"].keys()):
        old_file = JAVA_REF_DIR / path
        new_file = source / path
        old = old_file.read_text(encoding="utf-8").splitlines(keepends=True) if old_file.exists() else []
        new = new_file.read_text(encoding="utf-8").splitlines(keepends=True) if new_file.exists() else []
        if old != new:
            changed.append(path)
            diff_text.extend(difflib.unified_diff(old, new, "a/" + path, "b/" + path))
    tracked = set(state["java_to_python"].keys())
    untracked = []
    for directory in state["watched_java_dirs"]:
        for p in sorted((source / directory).rglob("*.java")):
            relative = p.relative_to(source).as_posix()
            if relative not in tracked:
                untracked.append(relative)
    return "".join(diff_text), changed, untracked


def mustang_version(source: Path) -> str:
    pom = source / "pom.xml"
    if not pom.exists():
        return ""
    match = re.search(r"<artifactId>core</artifactId>\s*<version>([^<]+)</version>", pom.read_text(encoding="utf-8"))
    return match.group(1) if match else ""


def write_report(state: dict, commit: dict, artifact_results: dict, changed_java: list, untracked: list,
                 checked_only: bool, kept_patches: list = (), obsolete_patches: list = (),
                 rule_updates: list = ()) -> str:
    # the first line is also the title of the pull request
    titles = []
    if commit["sha"] != state["commit"] or not rule_updates:
        titles.append("Sync with mustangproject %s" % commit["sha"][:7])
    if rule_updates:
        titles.append("New commits in the official rules")
    lines = [
        "# " + ", ".join(titles),
        "",
        "- Upstream: https://github.com/%s/commit/%s" % (state["repository"], commit["sha"]),
        "- Commit date: %s" % commit["date"],
        "- Previous commit: %s" % state["commit"],
        "- Mode: %s" % ("check only, nothing changed" if checked_only else "synced"),
        "- Created: %s" % datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "",
        "## Validation artefacts and test resources",
        "",
    ]
    for upstream_path, result in artifact_results.items():
        total = sum(len(v) for v in result.values())
        lines.append("### `%s` (%d changes)" % (upstream_path, total))
        for kind in ("added", "changed", "removed"):
            for f in result[kind]:
                lines.append("- %s: `%s`" % (kind, f))
        lines.append("")
    if kept_patches or obsolete_patches:
        lines += ["### Patched artefacts", ""]
        for patch in kept_patches:
            lines.append("- kept, not fixed upstream yet: `%s` (%s)" % (patch["path"], _code(patch["reason"])))
        for patch in obsolete_patches:
            lines.append("- DROPPED, upstream changed the file, check that it contains the fix: `%s` (%s)"
                         % (patch["path"], _code(patch["reason"])))
        lines.append("")
    if rule_updates:
        lines += ["## Official rules", "",
                  "Not copied automatically. Usually Mustang takes them over later; to use a fix earlier see "
                  "`artifact_patches` in UPSTREAM.md.", ""]
        for update in rule_updates:
            source = update["source"]
            lines += [
                "### `%s` (%s)" % (source["path"], source["repository"]),
                "",
                "- Official: %s" % _code(update["official_version"]),
                "- Used here: %s, %s" % (_code(update["used_version"]),
                                         "identical" if update["identical"] else "**differs**"),
                "- Changes: https://github.com/%s/compare/%s...%s"
                % (source["repository"], source["seen_commit"][:12], update["commits"][0]["sha"][:12]),
            ]
            for c in update["commits"]:
                lines.append("  - %s %s %s" % (c["date"], c["sha"][:7], _code(c["title"])))
            lines.append("")
    lines += ["## Java code to port", ""]
    if not changed_java and not untracked:
        lines.append("No changes in the tracked Java sources.")
    for path in changed_java:
        lines.append("- `%s` -> %s" % (path, state["java_to_python"][path]))
    for path in untracked:
        lines.append("- NEW, not yet mapped: `%s` (add it to java_to_python in upstream.json)" % path)
    if changed_java:
        lines += ["", "The complete diff is in `upstream/pending.diff`."]
    text = "\n".join(lines) + "\n"
    REPORT_FILE.write_text(text, encoding="utf-8")
    return text


def set_upstream_commit_in_package(sha: str) -> None:
    text = INIT_FILE.read_text(encoding="utf-8")
    text = re.sub(r'UPSTREAM_COMMIT = "[0-9a-f]+"', 'UPSTREAM_COMMIT = "%s"' % sha, text)
    INIT_FILE.write_text(text, encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ref", help="commit, tag or branch to sync to (default: the tracked branch)")
    parser.add_argument("--check", action="store_true", help="only report what would change")
    parser.add_argument("--mark-ported", action="store_true",
                        help="the pending Java changes have been ported: update UPSTREAM_COMMIT in the package")
    args = parser.parse_args(argv)

    state = load_state()

    if args.mark_ported:
        state["status"] = "ported"
        state["pending_java_changes"] = []
        save_state(state)
        set_upstream_commit_in_package(state["commit"])
        if DIFF_FILE.exists():
            DIFF_FILE.unlink()
        print("Marked %s as ported." % state["commit"])
        return 0

    commit = resolve_commit(state["repository"], args.ref or state["branch"])
    rule_updates = check_rule_sources(state)
    if commit["sha"] == state["commit"] and not args.ref and not rule_updates:
        print("Already at upstream %s (%s)." % (commit["sha"][:7], commit["date"]))
        if state.get("status") == "port-pending":
            print("Java changes are still waiting to be ported, see upstream/SYNC_REPORT.md.")
        return 0

    with tempfile.TemporaryDirectory(prefix="mustang-sync-") as tmp:
        source = download(state["repository"], commit["sha"], state, Path(tmp))
        artifact_results = {
            upstream_path: compare_dirs(source / upstream_path, ROOT / local_path)
            for upstream_path, local_path in state["artifacts"].items()
        }
        kept_patches, obsolete_patches = apply_patches(state, source, artifact_results)
        diff_text, changed_java, untracked = java_diff(state, source)
        has_changes = bool(changed_java or untracked or any(any(r.values()) for r in artifact_results.values()))

        report = write_report(state, commit, artifact_results, changed_java, untracked, checked_only=args.check,
                              kept_patches=kept_patches, obsolete_patches=obsolete_patches,
                              rule_updates=rule_updates)
        print(report)

        if args.check:
            changed = has_changes or rule_updates or commit["sha"] != state["commit"]
            return EXIT_UPSTREAM_CHANGED if changed else 0

        for upstream_path, local_path in state["artifacts"].items():
            mirror_dir(source / upstream_path, ROOT / local_path, artifact_results[upstream_path])

        if diff_text:
            DIFF_FILE.write_text(diff_text, encoding="utf-8")
        for path in state["java_to_python"].keys():
            new_file = source / path
            ref_file = JAVA_REF_DIR / path
            if new_file.exists():
                ref_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(new_file, ref_file)
            elif ref_file.exists():
                ref_file.unlink()

        previous_pending = state.get("pending_java_changes", [])
        pending = sorted(set(previous_pending) | set(changed_java) | set(untracked))
        state["commit"] = commit["sha"]
        state["commit_date"] = commit["date"]
        state["mustang_version"] = mustang_version(source) or state.get("mustang_version", "")
        state["pending_java_changes"] = pending
        state["artifact_patches"] = kept_patches
        for update in rule_updates:  # the entries of state["rule_sources"]
            update["source"]["seen_commit"] = update["commits"][0]["sha"]
        state["status"] = "port-pending" if pending else "ported"
        save_state(state)
        if not pending:
            set_upstream_commit_in_package(commit["sha"])

    print("Synced to %s. Status: %s" % (commit["sha"][:7], state["status"]))
    if state["status"] == "port-pending":
        print("Port the Java changes (upstream/pending.diff), run the tests, then: "
              "python scripts/sync_upstream.py --mark-ported")
    return 0


if __name__ == "__main__":
    sys.exit(main())
