#!/usr/bin/env python3
"""
publish_site.py — One-command Movie Night Hub builder, GitHub Pages publisher & Signal blurb generator.

1. Validates Obsidian data & rebuilds docs/ via build_site.py
2. Commits locally in the scratch repo (repo-local identity)
3. Pushes repo files to FuzzysaurusRex/movie-night `main` via the Antigravity GitHub plugin CLI (`gh` Git Data API)
4. Prints (and copies via wl-copy if available) the Signal weekly recap blurb
"""

from __future__ import annotations

import argparse
import base64
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List

sys.dont_write_bytecode = True

REPO_DIR = Path(__file__).resolve().parent
SKILL_SCRIPTS = Path.home() / ".gemini/config/skills/movie-night-lookup/scripts"
GH_BIN = Path.home() / ".gemini/config/plugins/github/skills/github/scripts/gh"
DEFAULT_REPO = "FuzzysaurusRex/movie-night"

PUBLISH_FILES = [
    ".gitignore",
    "README.md",
    "build_site.py",
    "omdb_ratings.py",
    "publish_site.py",
    "template.html",
    "docs/index.html",
    "docs/data.json",
    "docs/robots.txt",
    "tests/test_movie_night.py",
]

if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

from build_site import write_site  # noqa: E402
from movie_lookup import DEFAULT_HUB_URL, DEFAULT_MOVIE_DIR, MovieNightEngine  # noqa: E402


def _gh_api(args: List[str], input_json: Dict | None = None) -> Dict:
    gh_cmd = str(GH_BIN) if GH_BIN.is_file() else "gh"
    cmd = [gh_cmd, "api"] + args
    if input_json is not None:
        cmd += ["--input", "-"]
    proc = subprocess.run(
        cmd,
        input=json.dumps(input_json) if input_json is not None else None,
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"gh api {' '.join(args)} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def _local_git_commit(message: str) -> None:
    subprocess.run(["git", "-C", str(REPO_DIR), "add", "-A"], check=True)
    status = subprocess.run(
        ["git", "-C", str(REPO_DIR), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
    )
    if status.stdout.strip():
        subprocess.run(["git", "-C", str(REPO_DIR), "commit", "-m", message], check=True)


def push_via_github_api(repo: str, branch: str, message: str, full_sync: bool = False) -> str:
    rel_paths = PUBLISH_FILES if full_sync else ["docs/index.html", "docs/data.json", "docs/robots.txt"]
    files = [p for p in rel_paths if (REPO_DIR / p).is_file()]
    if not files:
        raise RuntimeError("No files found to publish.")

    # Bootstrap empty repo with README via Contents API if main branch doesn't exist yet
    try:
        ref = _gh_api([f"repos/{repo}/git/ref/heads/{branch}"])
        parent_sha = ref["object"]["sha"]
        parent_commit = _gh_api([f"repos/{repo}/git/commits/{parent_sha}"])
        base_tree = parent_commit["tree"]["sha"]
    except RuntimeError:
        readme_b64 = base64.b64encode((REPO_DIR / "README.md").read_bytes()).decode("ascii")
        _gh_api(
            ["-X", "PUT", f"repos/{repo}/contents/README.md"],
            input_json={"message": "Initial commit", "content": readme_b64, "branch": branch},
        )
        ref = _gh_api([f"repos/{repo}/git/ref/heads/{branch}"])
        parent_sha = ref["object"]["sha"]
        parent_commit = _gh_api([f"repos/{repo}/git/commits/{parent_sha}"])
        base_tree = parent_commit["tree"]["sha"]

    tree_entries = []
    for rel in files:
        content_bytes = (REPO_DIR / rel).read_bytes()
        blob = _gh_api(
            ["-X", "POST", f"repos/{repo}/git/blobs"],
            input_json={"content": base64.b64encode(content_bytes).decode("ascii"), "encoding": "base64"},
        )
        tree_entries.append({"path": rel, "mode": "100644", "type": "blob", "sha": blob["sha"]})

    new_tree = _gh_api(
        ["-X", "POST", f"repos/{repo}/git/trees"],
        input_json={"base_tree": base_tree, "tree": tree_entries},
    )
    if new_tree["sha"] == base_tree:
        return parent_sha

    new_commit = _gh_api(
        ["-X", "POST", f"repos/{repo}/git/commits"],
        input_json={"message": message, "tree": new_tree["sha"], "parents": [parent_sha]},
    )
    _gh_api(
        ["-X", "PATCH", f"repos/{repo}/git/refs/heads/{branch}"],
        input_json={"sha": new_commit["sha"], "force": False},
    )
    return new_commit["sha"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Build, publish, and generate Signal recap for Movie Night Hub")
    parser.add_argument("--repo", default=DEFAULT_REPO, help="GitHub owner/repo")
    parser.add_argument("--branch", default="main", help="Target branch")
    parser.add_argument("--url", default=DEFAULT_HUB_URL, help="Public GitHub Pages URL")
    parser.add_argument("--movie-dir", default=DEFAULT_MOVIE_DIR, help="Obsidian Movie Night path")
    parser.add_argument("--dry-run", action="store_true", help="Build and print Signal blurb without pushing")
    parser.add_argument("--full-sync", action="store_true", help="Push source/tests/docs (not just docs/)")
    args = parser.parse_args()

    payload = write_site(movie_dir=args.movie_dir, hub_url=args.url)
    msg = f"Update movie night: {datetime.now().strftime('%Y-%m-%d')}"
    if not args.dry_run:
        _local_git_commit(msg)
        commit_sha = push_via_github_api(args.repo, args.branch, msg, full_sync=args.full_sync)
        print(f"Published {args.repo}@{commit_sha[:7]} -> {args.url}")
    else:
        print(f"[DRY RUN] Built {len(payload['movies'])} movies -> {REPO_DIR / 'docs/index.html'}")

    engine = MovieNightEngine(args.movie_dir)
    blurb = engine.format_signal_blurb(hub_url=args.url)
    print("\n--- Signal Recap Blurb ---")
    print(blurb)
    print("--------------------------")
    if shutil.which("wl-copy"):
        try:
            subprocess.run(["wl-copy"], input=blurb, text=True, check=False)
            print("(Copied Signal blurb to clipboard)")
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
