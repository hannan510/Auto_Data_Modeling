"""
Git push helper: takes a directory of generated model artifacts and
commits + pushes them to a remote repo.

Requires the `git` binary on PATH. Returns a result dict so callers
can show success/failure to the user.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Dict, Optional


def _run(cmd, cwd, env=None) -> subprocess.CompletedProcess:
    """Run a git command and capture output."""
    return subprocess.run(
        cmd, cwd=str(cwd), capture_output=True, text=True,
        env=env, timeout=60,
    )


def push_artifacts(
    work_dir: Path,
    remote_url: str,
    branch: str = "main",
    commit_message: str = "Update data model artifacts",
    author_name: str = "Data Modeler",
    author_email: str = "data-modeler@local",
) -> Dict:
    """
    Initialize/refresh a git repo at `work_dir` and push to `remote_url`.

    Returns:
        {"ok": bool, "step": str, "message": str, "log": str}
    """
    work_dir = Path(work_dir)

    if not shutil.which("git"):
        return {
            "ok": False, "step": "precheck",
            "message": "`git` binary not found on PATH. Install Git first.",
            "log": "",
        }
    if not work_dir.exists():
        return {
            "ok": False, "step": "precheck",
            "message": f"Artifacts directory missing: {work_dir}",
            "log": "",
        }
    if not remote_url.strip():
        return {
            "ok": False, "step": "precheck",
            "message": "Remote URL is required.",
            "log": "",
        }

    log_lines = []

    def step(name, cmd, must_succeed=True):
        r = _run(cmd, work_dir)
        log_lines.append(f"$ {' '.join(cmd)}\n{r.stdout}{r.stderr}".rstrip())
        if must_succeed and r.returncode != 0:
            raise RuntimeError(name)
        return r

    try:
        # 1. Init repo if not already a git repo
        if not (work_dir / ".git").exists():
            step("git init", ["git", "init", "-b", branch])

        # 2. Configure local author identity (won't override global)
        step("set user.name",  ["git", "config", "user.name",  author_name])
        step("set user.email", ["git", "config", "user.email", author_email])

        # 3. Stage all files
        step("git add", ["git", "add", "-A"])

        # 4. Commit (allow-empty so a re-push without changes still creates a commit)
        step("git commit",
             ["git", "commit", "--allow-empty", "-m", commit_message])

        # 5. Make sure we are on the requested branch
        r = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], work_dir)
        current = r.stdout.strip()
        if current != branch:
            step("branch switch", ["git", "branch", "-M", branch])

        # 6. Set or update the `origin` remote
        r = _run(["git", "remote"], work_dir)
        if "origin" in r.stdout.split():
            step("remote set-url", ["git", "remote", "set-url", "origin", remote_url])
        else:
            step("remote add",     ["git", "remote", "add", "origin", remote_url])

        # 7. Push
        step("git push", ["git", "push", "-u", "origin", branch])

        return {
            "ok": True, "step": "done",
            "message": f"Pushed to {remote_url} on branch '{branch}'.",
            "log": "\n".join(log_lines),
        }
    except RuntimeError as e:
        return {
            "ok": False, "step": str(e),
            "message": f"Step '{e}' failed. See log for details.",
            "log": "\n".join(log_lines),
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False, "step": "timeout",
            "message": "git command timed out after 60s.",
            "log": "\n".join(log_lines),
        }
