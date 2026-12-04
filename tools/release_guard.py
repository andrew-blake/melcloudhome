"""Decide which release tag to create on a commit, or refuse.

Used by ``make release KIND=beta|stable COMMIT=<sha>``. Prints ``<tag> <full sha>``
on success; on refusal prints the reason on stderr and exits 1.

Files are read at COMMIT with ``git show``, never from the working tree: the
tag goes on COMMIT, so the checks must look at what COMMIT contains. A checkout
on another branch (or behind main) would otherwise pass or fail the wrong files.

A stable tag of X.Y.Z after pre-releases of X.Y.Z needs its graduation commit.
Graduation moves the ``[X.Y.Z]`` CHANGELOG date to the release day, while every
beta shares the base version, so the heading date is the one thing that tells a
graduated commit from a beta one: it must be later than the newest pre-release
tag's date. A stable tag can't be deleted once pushed (tag ruleset), hence the
check runs before the tag exists.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date

MANIFEST = "custom_components/melcloudhome/manifest.json"


def changelog_heading_date(changelog: str, version: str) -> date | None:
    m = re.search(
        rf"^## \[{re.escape(version)}\] - (\d{{4}}-\d{{2}}-\d{{2}})\s*$",
        changelog,
        re.MULTILINE,
    )
    return date.fromisoformat(m.group(1)) if m else None


def readme_whats_new_version(readme: str) -> str | None:
    # Same rule as the release workflow: the first "What's New" heading counts.
    m = re.search(r"^## What's New in v(\S+)", readme, re.MULTILINE)
    return m.group(1) if m else None


def _suffix_number(version: str, tag: str, kinds: str) -> int | None:
    m = re.fullmatch(rf"v{re.escape(version)}-(?:{kinds})\.(\d+)", tag)
    return int(m.group(1)) if m else None


def beta_problem(version: str, tags: list[str]) -> str | None:
    if f"v{version}" in tags:
        return (
            f"Refusing to tag a beta of {version}: v{version} is already released. "
            "Bump the version first."
        )
    return None


def next_beta_tag(version: str, tags: list[str]) -> str:
    numbers = [n for t in tags if (n := _suffix_number(version, t, "beta")) is not None]
    return f"v{version}-beta.{max(numbers, default=0) + 1}"


def newest_prerelease(
    version: str, tag_dates: dict[str, date]
) -> tuple[str, date] | None:
    found = [
        (d, n, t)
        for t, d in tag_dates.items()
        if (n := _suffix_number(version, t, "beta|rc")) is not None
    ]
    if not found:
        return None
    d, _, t = max(found)
    return t, d


def stable_problem(
    version: str, heading_date: date | None, tag_dates: dict[str, date]
) -> str | None:
    newest = newest_prerelease(version, tag_dates)
    if newest is None:
        return None
    tag, tag_date = newest
    if heading_date is not None and heading_date > tag_date:
        return None
    shown = heading_date.isoformat() if heading_date else "missing"
    if heading_date == tag_date:
        action = (
            f"The graduation is dated the same day as {tag}: on a later day, "
            f"re-date [{version}] to that day in a new PR, merge it, then tag"
        )
    else:
        action = "Merge the graduation PR first"
    return (
        f"Refusing to tag v{version}: the [{version}] CHANGELOG date ({shown}) "
        f"must be later than {tag} ({tag_date.isoformat()}), so a graduation "
        f"can't share the last beta's date. {action} "
        '(docs/release-process.md, "Graduating").'
    )


class RefusedError(Exception):
    pass


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True
    ).stdout


def _show(sha: str, path: str) -> str:
    try:
        return _git("show", f"{sha}:{path}")
    except subprocess.CalledProcessError as err:
        raise RefusedError(f"{path} not found at {sha[:7]}") from err


def _resolve(ref: str, label: str) -> str:
    try:
        return _git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").strip()
    except subprocess.CalledProcessError as err:
        raise RefusedError(f"unknown {label} {ref}") from err


def _check_commit(sha: str) -> tuple[str, date, dict[str, date]]:
    """Checks every tag needs at its commit; returns version, heading, tag dates."""
    try:
        _git("merge-base", "--is-ancestor", sha, "origin/main")
    except subprocess.CalledProcessError as err:
        raise RefusedError(
            f"{sha[:7]} is not on origin/main: merge its PR, fetch, then tag "
            "the merge commit."
        ) from err

    version = json.loads(_show(sha, MANIFEST)).get("version", "")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise RefusedError(f"manifest version {version!r} at {sha[:7]} is not X.Y.Z")
    heading = changelog_heading_date(_show(sha, "CHANGELOG.md"), version)
    if heading is None:
        raise RefusedError(
            f"CHANGELOG.md at {sha[:7]} has no '## [{version}] - YYYY-MM-DD'"
        )
    readme_version = readme_whats_new_version(_show(sha, "README.md"))
    if readme_version != version:
        raise RefusedError(
            f'README.md at {sha[:7]}: first "What\'s New" heading is '
            f"v{readme_version}, expected v{version}"
        )

    tag_dates = {}
    for line in _git(
        "for-each-ref",
        "--format=%(refname:short) %(creatordate:short)",
        f"refs/tags/v{version}*",
    ).splitlines():
        name, _, day = line.partition(" ")
        tag_dates[name] = date.fromisoformat(day)
    return version, heading, tag_dates


def _decide(kind: str, commit: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        raise RefusedError(
            f"COMMIT must be a hex SHA (7-40 chars), not {commit!r}: "
            "name the verified merge commit."
        )
    sha = _resolve(commit, "commit")
    version, heading, tag_dates = _check_commit(sha)
    tags = list(tag_dates)
    if kind == "beta":
        if problem := beta_problem(version, tags):
            raise RefusedError(problem)
        tag = next_beta_tag(version, tags)
    else:
        tag = f"v{version}"
        if tag in tags:
            raise RefusedError(f"tag {tag} already exists")
        if problem := stable_problem(version, heading, tag_dates):
            raise RefusedError(problem)
    return f"{tag} {sha}"


def _verify_tag(name: str) -> None:
    """Check an existing tag, however it was made (used by the pre-push hook).

    Same checks as creating it, minus "the tag must not exist yet".
    """
    m = re.fullmatch(r"v(\d+\.\d+\.\d+)(-(?:beta|rc)\.\d+)?", name)
    if not m:
        raise RefusedError(f"{name} is not a release tag name (vX.Y.Z[-beta.N])")
    sha = _resolve(name, "tag")
    version, heading, tag_dates = _check_commit(sha)
    if version != m.group(1):
        raise RefusedError(
            f"{name} points at {sha[:7]}, whose manifest version is {version}"
        )
    if m.group(2):
        problem = beta_problem(version, list(tag_dates))
    else:
        problem = stable_problem(version, heading, tag_dates)
    if problem:
        raise RefusedError(problem)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Decide which release tag to create on a commit."
    )
    parser.add_argument("--kind", choices=["beta", "stable"])
    parser.add_argument("--commit")
    parser.add_argument("--verify-tag", metavar="NAME")
    args = parser.parse_args(argv)
    if not args.verify_tag and not (args.kind and args.commit):
        parser.error("give --kind and --commit, or --verify-tag")
    try:
        if args.verify_tag:
            _verify_tag(args.verify_tag)
        else:
            print(_decide(args.kind, args.commit))
    except RefusedError as err:
        print(f"❌ {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
