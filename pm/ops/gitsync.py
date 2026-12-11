"""Git plumbing for the two kinds of writers.

* commit_state()  — the watcher / EOD job (GitHub Actions) commits derived state straight to main.
* agent_sync()    — the Claude PM commits its orders + journal to a `claude/...` branch; the ingest
                    workflow validates and merges it. The agent never writes main directly.
"""
from __future__ import annotations

import subprocess
import time
from datetime import datetime

from ..clock import now_ist
from ..config import Ctx

STATE_PATHS = ["state", "STATUS.md", "reports", "exports"]
AGENT_PATHS = ["state/events.jsonl", "journal", "research", "reports/weekly"]
DERIVED = ("state/snapshot.json", "state/watcher_state.json", "state/nav.csv", "STATUS.md")
DERIVED_PREFIXES = ("exports/", "reports/daily/")


def git(ctx: Ctx, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ctx.root, check=check, capture_output=True, text=True)


def session_identity(ctx: Ctx) -> list[str]:
    """`git -c` arguments that author a Claude-session commit as the repository owner's GitHub account."""
    g = ctx.settings.get("git", {})
    email = (g.get("session_author_email") or "").strip()
    if not email:
        return []
    return ["-c", f"user.name={g.get('session_author_name') or 'Claude'}", "-c", f"user.email={email}"]


def current_branch(ctx: Ctx) -> str:
    return git(ctx, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()


def _staged(ctx: Ctx) -> bool:
    return git(ctx, "diff", "--cached", "--quiet", check=False).returncode != 0


def _resolve_derived_conflicts(ctx: Ctx) -> bool:
    conflicted = git(ctx, "diff", "--name-only", "--diff-filter=U").stdout.split()
    for f in conflicted:
        if f in DERIVED or f.startswith(DERIVED_PREFIXES):
            # during a rebase "theirs" is the commit being replayed = our fresher derived output
            git(ctx, "checkout", "--theirs", "--", f)
            git(ctx, "add", f)
        else:
            return False
    return True


def commit_state(ctx: Ctx, message: str, branch: str = "main", retries: int = 5) -> bool:
    paths = [p for p in STATE_PATHS if (ctx.root / p).exists()]
    git(ctx, "add", "--", *paths)
    if not _staged(ctx):
        return False
    git(ctx, "commit", "-m", message)
    for attempt in range(retries):
        if git(ctx, "push", "origin", f"HEAD:{branch}", check=False).returncode == 0:
            return True
        r = git(ctx, "pull", "--rebase", "origin", branch, check=False)
        while r.returncode != 0:
            if not _resolve_derived_conflicts(ctx):
                git(ctx, "rebase", "--abort", check=False)
                raise RuntimeError(f"unresolvable rebase conflict: {r.stdout}{r.stderr}")
            r = git(ctx, "-c", "core.editor=true", "rebase", "--continue", check=False)
        time.sleep(2 * (attempt + 1))
    raise RuntimeError("push failed after retries")


def agent_sync(ctx: Ctx, message: str, now: datetime | None = None) -> str:
    now = now or now_ist()
    branch = current_branch(ctx)
    if not branch.startswith("claude/"):
        branch = f"claude/pm-{now.strftime('%Y%m%d-%H%M%S')}"
        git(ctx, "checkout", "-b", branch)
    paths = [p for p in AGENT_PATHS if (ctx.root / p).exists()]
    git(ctx, "add", "--", *paths)
    if _staged(ctx):
        git(ctx, *session_identity(ctx), "commit", "-m", message)
    for attempt in range(4):
        r = git(ctx, "push", "-u", "origin", branch, check=False)
        if r.returncode == 0:
            return branch
        time.sleep(2 ** (attempt + 1))
    raise RuntimeError(f"push failed: {r.stderr}")
