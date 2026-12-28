#!/usr/bin/env python3
"""Fail closed before a Windows release tag is created or published.

Usage: python scripts/guard_release_windows.py [--tag v1.7.0-win]

The guard checks both the configured Git remote and GitHub Releases API. It does
not delete or modify tags/releases; untagged historical drafts only warn.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
TAG_RE = re.compile(r"^v\d+\.\d+\.\d+-win$")
API = "https://api.github.com"


def _default_tag() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^\"]+)"', text, re.M)
    if not match:
        raise ValueError("pyproject.toml version is missing")
    return f"v{match.group(1)}-win"


def _repo_from_remote(remote: str = "origin") -> tuple[str, str]:
    result = subprocess.run(
        ["git", "remote", "get-url", remote], cwd=ROOT,
        check=False, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"unable to read git remote {remote!r}: {result.stderr.strip()}")
    value = result.stdout.strip()
    match = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?$", value, re.I)
    if not match:
        raise ValueError(f"remote {remote!r} is not a GitHub owner/repository URL")
    return match.group(1), match.group(2)


def _git_tag_exists(tag: str, remote: str = "origin") -> bool:
    result = subprocess.run(
        ["git", "ls-remote", "--tags", "--refs", remote, f"refs/tags/{tag}"],
        cwd=ROOT, check=False, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"git ls-remote failed: {result.stderr.strip()}")
    return bool(result.stdout.strip())


def _github_token() -> str | None:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        return token.strip() or None
    try:
        result = subprocess.run(
            ["gh", "auth", "token"], cwd=ROOT, check=False,
            capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode == 0:
        return result.stdout.strip() or None
    return None


def _api_request(url: str, *, token: str | None = None):
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "momo-uta-windows-release-guard",
    }
    token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8")), response.headers.get("Link", "")
    except HTTPError as exc:
        raise RuntimeError(f"GitHub API returned HTTP {exc.code} for {url}") from exc
    except (URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"GitHub API request failed for {url}: {exc}") from exc


def _next_page(link: str) -> str | None:
    for part in link.split(","):
        if 'rel="next"' not in part:
            continue
        match = re.search(r"<([^>]+)>", part)
        if not match:
            raise RuntimeError("GitHub releases endpoint returned a malformed pagination link")
        url = match.group(1)
        parsed = urlsplit(url)
        api = urlsplit(API)
        if (parsed.scheme != "https" or parsed.netloc.casefold() != api.netloc.casefold()
                or not parsed.path.startswith("/repos/")):
            raise RuntimeError("GitHub releases pagination link is outside api.github.com")
        return url
    return None


def guard_release(tag: str, repo: str, *, remote: str = "origin") -> list[str]:
    """Raise on any unsafe/unknown state; return untagged-draft warnings."""
    if not TAG_RE.fullmatch(tag):
        raise ValueError(f"invalid Windows release tag: {tag!r}")
    owner_repo = repo.split("/", 1)
    if len(owner_repo) != 2 or not all(owner_repo):
        raise ValueError("repository must be OWNER/REPO")
    owner, name = owner_repo
    token = _github_token()
    if not token:
        raise RuntimeError("GitHub authentication required: set GITHUB_TOKEN/GH_TOKEN or run gh auth login")

    if _git_tag_exists(tag, remote):
        raise RuntimeError(f"refusing release: tag {tag} already exists on {remote}")

    # Resolve the repository first: a 404 here may mean private/hidden, not a
    # missing release. Treat that ambiguity as a hard failure (fail closed).
    repository, _ = _api_request(
        f"{API}/repos/{quote(owner)}/{quote(name)}", token=token)
    # A matching repository name alone is not proof that the authenticated API
    # view is complete; require explicit, internally consistent visibility data.
    full_name = repository.get("full_name") if isinstance(repository, dict) else None
    visibility = repository.get("visibility") if isinstance(repository, dict) else None
    private = repository.get("private") if isinstance(repository, dict) else None
    expected_private = visibility != "public"
    if (not isinstance(full_name, str) or full_name.casefold() != repo.casefold()
            or visibility not in {"public", "private", "internal"}
            or not isinstance(private, bool) or private != expected_private):
        raise RuntimeError(f"GitHub repository {repo} could not be verified")

    warnings = []
    next_url = f"{API}/repos/{quote(owner)}/{quote(name)}/releases?per_page=100&page=1"
    while next_url:
        releases, link = _api_request(next_url, token=token)
        if not isinstance(releases, list):
            raise RuntimeError("GitHub releases endpoint returned a non-list payload")
        for item in releases:
            if not isinstance(item, dict):
                raise RuntimeError("GitHub releases endpoint returned a malformed release entry")
            draft_tag = str(item.get("tag_name") or "").strip()
            if draft_tag == tag:
                status = "draft" if item.get("draft") else "published"
                raise RuntimeError(f"refusing release: tag {tag} already has a {status} release")
            if item.get("draft") and (not draft_tag or draft_tag.startswith("untagged-")):
                warnings.append(
                    f"untagged historical draft left untouched: {item.get('name') or item.get('html_url') or '(unnamed)'}")
        next_url = _next_page(link)
    return warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default=None, help="target tag (default: v<version>-win)")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"),
                        help="GitHub OWNER/REPO (default: GITHUB_REPOSITORY or origin remote)")
    parser.add_argument("--remote", default="origin", help="git remote used for tag check")
    args = parser.parse_args(argv)
    try:
        tag = args.tag or _default_tag()
        repo = args.repo or "/".join(_repo_from_remote(args.remote))
        warnings = guard_release(tag, repo, remote=args.remote)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"release guard: REFUSED: {exc}", file=sys.stderr)
        return 1
    for warning in warnings:
        print(f"release guard: WARNING: {warning}", file=sys.stderr)
    print(f"release guard: allowed to create new tag {tag} for {repo}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
