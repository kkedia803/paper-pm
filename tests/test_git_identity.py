import subprocess

from pm.ops.gitsync import session_identity


def test_session_identity_uses_configured_author(ctx):
    ctx.settings["git"] = {"session_author_name": "Claude", "session_author_email": "1+owner@users.noreply.github.com"}
    assert session_identity(ctx) == ["-c", "user.name=Claude", "-c", "user.email=1+owner@users.noreply.github.com"]


def test_session_identity_empty_when_unset(ctx):
    ctx.settings["git"] = {"session_author_email": ""}
    assert session_identity(ctx) == []


def test_repo_setting_is_a_github_noreply_address():
    from pm.config import get_ctx
    from pathlib import Path
    email = get_ctx(Path(__file__).resolve().parent.parent).settings["git"]["session_author_email"]
    assert email.endswith("@users.noreply.github.com") and email.split("+")[0].isdigit()


def test_commit_carries_the_configured_author(ctx, tmp_path):
    ctx.settings["git"] = {"session_author_name": "Claude", "session_author_email": "1+owner@users.noreply.github.com"}
    repo = tmp_path / "r"
    repo.mkdir()
    run = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, text=True).stdout
    run("init", "-q")
    (repo / "f.txt").write_text("x")
    run("add", "f.txt")
    run(*session_identity(ctx), "commit", "-qm", "t")
    assert run("log", "-1", "--format=%ae|%an").strip() == "1+owner@users.noreply.github.com|Claude"
