"""Publish the current code to the PUBLIC repo without any private files or dev history.

    python tools/publish_public.py -m "What changed (shown on the public repo)"
    python tools/publish_public.py --dry-run          # show what would be published, change nothing

How it works (all inside this one git repo, no second checkout needed):
1. Takes the file tree of the latest commit on `main` (uncommitted changes are NOT published).
2. Removes every path listed in `.publicignore` (savestate.md, private/, ...).
3. Safety check: no excluded path may remain, and no file may contain any line of `private/publish_guard.txt`
   (your private strings: home coordinates, personal email, ...; that file is itself never published).
4. Makes ONE commit on the local `public` branch. That branch has its own history (it never contains a dev
   commit, so nothing from the private repo's history can leak), then pushes it to `public` remote -> `main`.

Remotes: `origin` = private dev repo (jeremyriel/dx-hq-dev), `public` = public repo (jeremyriel/dx-hq).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def git(*args: str, env: dict | None = None, check: bool = True, binary: bool = False):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, env={**os.environ, **(env or {})})
    if check and r.returncode != 0:
        sys.exit(f"git {' '.join(args)} failed:\n{r.stderr.decode(errors='replace')}")
    return r.stdout if binary else r.stdout.decode(errors="replace").strip()


def excluded_patterns() -> list[str]:
    f = ROOT / ".publicignore"
    lines = f.read_text(encoding="utf-8").splitlines() if f.exists() else []
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]


def guard_strings() -> list[bytes]:
    f = ROOT / "private" / "publish_guard.txt"
    if not f.exists():
        print("note: private/publish_guard.txt not found, so only the path check runs")
        return []
    return [ln.strip().encode() for ln in f.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-m", "--message", default="", help="commit message for the public repo")
    ap.add_argument("--source", default="main", help="dev branch to publish (default: main)")
    ap.add_argument("--branch", default="public", help="local branch that mirrors the public repo")
    ap.add_argument("--remote", default="public", help="git remote of the public repo")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    if git("status", "--porcelain", "--untracked-files=no"):
        print("note: you have uncommitted changes; only what is committed on", a.source, "is published")
    src = git("rev-parse", "--verify", a.source)

    # 1-2. build the public tree in a throw-away index
    with tempfile.TemporaryDirectory() as td:
        env = {"GIT_INDEX_FILE": str(Path(td) / "index")}
        git("read-tree", src, env=env)
        pats = excluded_patterns()
        for p in pats:
            git("rm", "-r", "--cached", "--quiet", "--ignore-unmatch", "--", p, env=env)
        tree = git("write-tree", env=env)

    # 3. safety checks on exactly what will be published
    files = git("ls-tree", "-r", "--name-only", tree).splitlines()
    leaked = [f for f in files for p in pats if f == p.rstrip("/") or f.startswith(p.rstrip("/") + "/")]
    if leaked:
        sys.exit(f"refusing to publish, private paths still present: {leaked}")
    guards = guard_strings()
    if guards:
        hits = []
        for line in git("ls-tree", "-r", tree).splitlines():
            meta, path = line.split("\t", 1)
            _mode, kind, sha = meta.split()
            if kind != "blob":
                continue
            blob = git("cat-file", "-p", sha, binary=True)
            hits += [f"{path}: contains a private string ({g[:3].decode(errors='replace')}…)" for g in guards if g in blob]
        if hits:
            sys.exit("refusing to publish, private data found:\n  " + "\n  ".join(hits))
    print(f"public tree: {len(files)} files ({len(pats)} private patterns excluded, {len(guards)} private strings checked: clean)")

    # 4. one commit on the public branch (own history), then push
    parent = git("rev-parse", "--verify", "-q", f"refs/heads/{a.branch}", check=False)
    if parent and git("rev-parse", f"{parent}^{{tree}}") == tree:
        print("public repo is already up to date: nothing to publish")
        return
    msg = a.message or ("Initial public release" if not parent else f"Update from dev {src[:7]}")
    if a.dry_run:
        changed = git("diff", "--stat", parent, tree) if parent else f"{len(files)} files (first publish)"
        print(f"[dry run] would commit to '{a.branch}' and push to {a.remote}/main:\n  {msg}\n{changed}")
        return
    commit = git("commit-tree", tree, *(["-p", parent] if parent else []), "-m", msg)
    git("update-ref", f"refs/heads/{a.branch}", commit)
    git("push", a.remote, f"{a.branch}:main")
    print(f"published {commit[:7]} to {a.remote} (main): {msg}")


if __name__ == "__main__":
    main()
