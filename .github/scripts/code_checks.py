"""Determine whether the checked-out change needs the full code checks."""

import os
from pathlib import Path
import re
import subprocess
import sys

DOCUMENTATION = {
    b"AGENTS.md",
    b"README.md",
    b"CHANGELOG.md",
    b"CONTRIBUTING.md",
    b"MIGRATION.md",
    b"info.md",
}


def needs_checks(event, base, head, repository=None):
    """Skip only regular documentation additions or edits in a known Git range."""
    if event not in {"pull_request", "push"}:
        return True
    if not all(re.fullmatch(r"[0-9a-f]{40}", sha or "") for sha in (base, head)):
        return True
    if base == "0" * 40:
        return True

    try:
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", base, head],
            cwd=repository, check=True, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        changed = subprocess.check_output(
            ["git", "diff", "--raw", "-z", "--no-renames", "--no-ext-diff",
             base, head, "--"],
            cwd=repository, stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        return True

    # With rename detection disabled, each entry contains a header and one path.
    # Empty, malformed, deleted, executable, or type-changed entries run the checks.
    if not changed or not changed.endswith(b"\0"):
        return True
    entries = changed[:-1].split(b"\0")
    if len(entries) % 2:
        return True
    for header, path in zip(entries[::2], entries[1::2], strict=True):
        fields = header.split()
        if len(fields) != 5 or path not in DOCUMENTATION:
            return True
        old_mode, new_mode, _, _, status = fields
        if new_mode != b"100644" or (old_mode, status) not in {
            (b":100644", b"M"), (b":000000", b"A"),
        }:
            return True
    return False


if __name__ == "__main__":
    run = needs_checks(
        os.environ.get("EVENT_NAME"),
        os.environ.get("BASE_SHA"),
        os.environ.get("HEAD_SHA"),
    )
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(f"run={str(run).lower()}\n")
    sys.stdout.write(
        "Code checks required\n" if run else "Documentation only: skipping code checks\n"
    )
