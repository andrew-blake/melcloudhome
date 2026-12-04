"""Tests for tools/release_guard.py.

Run with: make test-api
"""

import json
import os
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from tools.release_guard import (
    beta_problem,
    changelog_heading_date,
    main,
    newest_prerelease,
    next_beta_tag,
    readme_whats_new_version,
    stable_problem,
)


def test_next_beta_tag_counts_numerically() -> None:
    assert (
        next_beta_tag("2.7.0", ["v2.7.0-beta.9", "v2.7.0-beta.10", "v2.6.4"])
        == "v2.7.0-beta.11"
    )
    assert next_beta_tag("2.7.0", []) == "v2.7.0-beta.1"
    assert next_beta_tag("2.7.1", ["v2.7.0-beta.2", "v2.8.0-beta.1"]) == "v2.7.1-beta.1"


def test_stable_refused_when_heading_predates_last_beta() -> None:
    """The 2026-12-03 case: v2.7.0 tagged before the graduation PR merged."""
    tags = {"v2.7.0-beta.1": date(2026, 11, 28), "v2.7.0-beta.2": date(2026, 12, 2)}
    msg = stable_problem("2.7.0", date(2026, 11, 28), tags)
    assert msg and "v2.7.0-beta.2" in msg and "2026-11-28" in msg


def test_stable_refused_on_same_day_as_last_beta() -> None:
    msg = stable_problem(
        "2.7.0", date(2026, 12, 2), {"v2.7.0-beta.2": date(2026, 12, 2)}
    )
    assert msg and "must be later than" in msg
    # The PR may already have merged with the beta's date: say what to do instead.
    assert "same day" in msg and "later day" in msg
    assert "Merge the graduation PR first" not in msg


def test_stable_allowed_after_graduation() -> None:
    assert (
        stable_problem("2.7.0", date(2026, 12, 3), {"v2.7.0-beta.2": date(2026, 12, 2)})
        is None
    )


def test_stable_allowed_with_no_prereleases() -> None:
    assert (
        stable_problem(
            "2.6.4", date(2026, 11, 21), {"v2.7.0-beta.1": date(2026, 11, 28)}
        )
        is None
    )


def test_stable_refused_without_changelog_heading() -> None:
    assert stable_problem("2.7.0", None, {"v2.7.0-beta.2": date(2026, 12, 2)})


def test_changelog_heading_date_and_readme() -> None:
    cl = "# Changelog\n\n## [2.7.0] - 2026-12-03\n\n### Fixed\n\n## [2.6.4] - 2026-11-21\n"
    assert changelog_heading_date(cl, "2.7.0") == date(2026, 12, 3)
    assert changelog_heading_date(cl, "2.7.1") is None
    assert (
        readme_whats_new_version("## What's New in v2.7.0\n\n## What's New in v2.6.4\n")
        == "2.7.0"
    )
    assert readme_whats_new_version("# MELCloud\n") is None


def test_beta_refused_when_stable_exists() -> None:
    assert beta_problem("2.7.0", ["v2.7.0-beta.2", "v2.7.0"])
    assert beta_problem("2.7.1", ["v2.7.0"]) is None


def test_rc_counts_as_prerelease() -> None:
    assert stable_problem("2.0.0", date(2026, 1, 5), {"v2.0.0-rc.2": date(2026, 1, 5)})


def test_newest_prerelease_breaks_date_ties_numerically() -> None:
    tags = {
        "v2.7.0-beta.9": date(2026, 12, 2),
        "v2.7.0-beta.10": date(2026, 12, 2),
        "v2.7.0": date(2026, 12, 3),
        "v2.7.0-alpha.1": date(2026, 12, 9),
    }
    assert newest_prerelease("2.7.0", tags) == ("v2.7.0-beta.10", date(2026, 12, 2))
    assert newest_prerelease("2.7.1", tags) is None


GIT_ISOLATION = [
    "-c",
    "user.name=t",
    "-c",
    "user.email=t@t",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "tag.gpgsign=false",
]


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(  # noqa: S603 -- fixed git argv in a temp repo
        ["git", *GIT_ISOLATION, *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **(env or {})},
    ).stdout.strip()


def _write_release_files(repo: Path, version: str, heading_date: str) -> None:
    manifest = repo / "custom_components" / "melcloudhome" / "manifest.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"domain": "melcloudhome", "version": version}))
    (repo / "CHANGELOG.md").write_text(
        f"# Changelog\n\n## [{version}] - {heading_date}\n\n### Fixed\n\n- x\n"
    )
    (repo / "README.md").write_text(f"# MELCloud\n\n## What's New in v{version}\n")


@pytest.mark.skipif(shutil.which("git") is None, reason="git not on PATH")
def test_cli_reads_files_at_commit_not_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The maintainer's git config signs commits through 1Password: keep it out.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = tmp_path
    _git(repo, "init", "-q", "-b", "main")

    _write_release_files(repo, "2.7.0", "2026-11-28")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "A: beta")
    sha_a = _git(repo, "rev-parse", "HEAD")
    _git(
        repo,
        "tag",
        "-a",
        "v2.7.0-beta.1",
        "-m",
        "beta",
        sha_a,
        env={"GIT_COMMITTER_DATE": "2026-12-02T10:00:00Z"},
    )

    _write_release_files(repo, "2.7.0", "2026-12-03")
    _git(repo, "commit", "-q", "-am", "B: graduation")
    sha_b = _git(repo, "rev-parse", "HEAD")
    _git(repo, "update-ref", "refs/remotes/origin/main", sha_b)

    # Worktree at A (old CHANGELOG date): the decision must still use B's files.
    _git(repo, "checkout", "-q", sha_a)
    monkeypatch.chdir(repo)
    capsys.readouterr()

    assert main(["--kind", "stable", "--commit", sha_b[:7]]) == 0
    assert capsys.readouterr().out.strip() == f"v2.7.0 {sha_b}"

    assert main(["--kind", "stable", "--commit", sha_a]) == 1
    assert "v2.7.0-beta.1" in capsys.readouterr().err

    assert main(["--kind", "beta", "--commit", sha_b]) == 0
    assert capsys.readouterr().out.strip() == f"v2.7.0-beta.2 {sha_b}"

    assert main(["--kind", "stable", "--commit", "HEAD"]) == 1
    assert "hex SHA" in capsys.readouterr().err

    assert main(["--kind", "stable", "--commit", "deadbeef"]) == 1
    assert "unknown commit" in capsys.readouterr().err

    _git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    assert main(["--kind", "stable", "--commit", sha_b]) == 1
    assert "origin/main" in capsys.readouterr().err


@pytest.mark.skipif(shutil.which("git") is None, reason="git not on PATH")
def test_verify_tag_checks_an_existing_tag_at_its_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--verify-tag (the pre-push hook) checks a tag however it was made."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = tmp_path
    _git(repo, "init", "-q", "-b", "main")
    _write_release_files(repo, "2.7.0", "2026-11-28")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "A: beta")
    sha_a = _git(repo, "rev-parse", "HEAD")
    beta_date = {"GIT_COMMITTER_DATE": "2026-12-02T10:00:00Z"}
    _git(repo, "tag", "-a", "v2.7.0-beta.1", "-m", "b", sha_a, env=beta_date)
    _write_release_files(repo, "2.7.0", "2026-12-03")
    _git(repo, "commit", "-q", "-am", "B: graduation")
    sha_b = _git(repo, "rev-parse", "HEAD")
    _git(repo, "update-ref", "refs/remotes/origin/main", sha_b)
    _write_release_files(repo, "2.7.0", "2026-12-04")
    _git(repo, "commit", "-q", "-am", "C: not on origin/main")
    monkeypatch.chdir(repo)
    capsys.readouterr()

    assert main(["--verify-tag", "v2.7.0-beta.1"]) == 0

    _git(repo, "tag", "-a", "v2.7.0-beta.2", "-m", "b", "HEAD")
    assert main(["--verify-tag", "v2.7.0-beta.2"]) == 1
    assert "origin/main" in capsys.readouterr().err

    _git(repo, "tag", "-a", "v2.7.0", "-m", "s", sha_a)
    assert main(["--verify-tag", "v2.7.0"]) == 1
    assert "must be later than" in capsys.readouterr().err

    _git(repo, "tag", "-d", "v2.7.0")
    _git(repo, "tag", "-d", "v2.7.0-beta.2")
    _git(repo, "tag", "-a", "v2.7.0", "-m", "s", sha_b)
    assert main(["--verify-tag", "v2.7.0"]) == 0

    _git(repo, "tag", "-a", "v2.7.0-beta.3", "-m", "b", sha_b)
    assert main(["--verify-tag", "v2.7.0-beta.3"]) == 1
    assert "already released" in capsys.readouterr().err

    _git(repo, "tag", "-a", "v2.7.1", "-m", "s", sha_b)
    assert main(["--verify-tag", "v2.7.1"]) == 1
    assert "manifest" in capsys.readouterr().err

    _git(repo, "tag", "vfoo", sha_b)
    assert main(["--verify-tag", "vfoo"]) == 1
    assert "not a release tag name" in capsys.readouterr().err
