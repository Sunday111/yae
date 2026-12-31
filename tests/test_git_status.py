from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from yae import git
from yae.commands.base import CommandContext
from yae.commands.git_status import GitStatusCommand


def _run_git(repo: Path, *args: str) -> None:
    subprocess.check_call(["git", "-C", repo.as_posix(), *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_repo(path: Path) -> None:
    path.mkdir(parents=True)
    subprocess.check_call(["git", "init", "-b", "main", path.as_posix()], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _run_git(path, "config", "user.email", "test@example.com")
    _run_git(path, "config", "user.name", "Test User")
    (path / "file.txt").write_text("content\n", encoding="utf-8")
    _run_git(path, "add", "file.txt")
    _run_git(path, "commit", "-m", "initial")


def test_status_short_reports_dirty_clean_and_non_repo(tmp_path: Path) -> None:
    clean = tmp_path / "clean"
    dirty = tmp_path / "dirty"
    make_repo(clean)
    make_repo(dirty)
    (dirty / "untracked.txt").write_text("x\n", encoding="utf-8")

    assert git.status_short(clean) == []
    assert git.status_short(dirty) == ["?? untracked.txt"]
    assert git.status_short(tmp_path / "not-a-repo") is None


def _context_for(root: Path, monkeypatch) -> CommandContext:
    monkeypatch.chdir(root)
    app = root / "app"
    app.mkdir(exist_ok=True)
    (app / "yae_project.json").write_text('{"name":"app"}')
    workspace = {"version": 1, "projects": ["app"], "active_project": "app", "overrides": {}}
    (root / "yae_workspace.json").write_text(json.dumps(workspace))
    return CommandContext.from_args(argparse.Namespace())


def test_git_status_shows_only_changed_by_default(tmp_path, monkeypatch, capsys) -> None:
    root = tmp_path / "repositories"
    root.mkdir()
    make_repo(root / "deps" / "clean-repo")
    make_repo(root / "deps" / "dirty-repo")
    (root / "deps" / "dirty-repo" / "new.txt").write_text("x\n", encoding="utf-8")

    context = _context_for(root, monkeypatch)
    GitStatusCommand().run(context, argparse.Namespace(all=False))

    out = capsys.readouterr().out
    assert "deps/dirty-repo" in out
    assert "new.txt" in out
    assert "deps/clean-repo" not in out


def test_git_status_all_lists_clean_repositories(tmp_path, monkeypatch, capsys) -> None:
    root = tmp_path / "repositories"
    root.mkdir()
    make_repo(root / "deps" / "clean-repo")

    context = _context_for(root, monkeypatch)
    GitStatusCommand().run(context, argparse.Namespace(all=True))

    out = capsys.readouterr().out
    assert "deps/clean-repo" in out
    assert "clean" in out


def test_git_status_discovers_immediate_dependencies(tmp_path, monkeypatch, capsys) -> None:
    root = tmp_path / "repositories"
    root.mkdir()
    repo = root / "deps" / "project"
    make_repo(repo)
    (repo / "new.txt").write_text("x\n", encoding="utf-8")

    context = _context_for(root, monkeypatch)
    GitStatusCommand().run(context, argparse.Namespace(all=False))

    out = capsys.readouterr().out
    assert "deps/project" in out
    assert "new.txt" in out


def test_git_status_discovery_does_not_follow_symlinks_outside_root(tmp_path, monkeypatch, capsys) -> None:
    root = tmp_path / "repositories"
    root.mkdir()
    outside = tmp_path / "outside"
    make_repo(outside)
    (outside / "new.txt").touch()
    (root / "deps").mkdir()
    (root / "deps" / "alias").symlink_to(outside, target_is_directory=True)
    (root / "deps" / "nested").mkdir()
    make_repo(root / "deps" / "nested" / "external")
    (root / "deps" / "nested" / "external" / "ignored.txt").touch()

    context = _context_for(root, monkeypatch)
    GitStatusCommand().run(context, argparse.Namespace(all=False))
    assert "No repositories with changes." in capsys.readouterr().out


def test_git_status_shows_registered_projects_only(tmp_path, monkeypatch, capsys) -> None:
    make_repo(tmp_path / "app")
    make_repo(tmp_path / "other")
    source = tmp_path / "app" / "src" / "nested"
    source.mkdir(parents=True)
    (tmp_path / "app" / "changed.txt").touch()
    (tmp_path / "other" / "ignored.txt").touch()
    make_repo(tmp_path / "deps" / "shared")
    (tmp_path / "deps" / "shared" / "library.txt").touch()
    context = _context_for(tmp_path, monkeypatch)
    monkeypatch.chdir(source)
    GitStatusCommand().run(context, argparse.Namespace(all=False))
    output = capsys.readouterr().out
    assert "changed.txt" in output and "library.txt" in output and "ignored.txt" not in output


def test_git_status_labels_checkouts_relative_to_symlinked_root(tmp_path, monkeypatch, capsys) -> None:
    real_root = tmp_path / "real-repositories"
    real_root.mkdir()
    repo = real_root / "deps" / "project"
    make_repo(repo)
    (repo / "new.txt").write_text("x\n", encoding="utf-8")
    linked_root = tmp_path / "repositories"
    linked_root.symlink_to(real_root, target_is_directory=True)

    context = _context_for(linked_root, monkeypatch)
    GitStatusCommand().run(context, argparse.Namespace(all=False))

    out = capsys.readouterr().out
    assert "deps/project" in out
    assert real_root.as_posix() not in out


def test_git_status_reports_nothing_when_all_clean(tmp_path, monkeypatch, capsys) -> None:
    root = tmp_path / "repositories"
    root.mkdir()
    make_repo(root / "deps" / "clean-repo")

    context = _context_for(root, monkeypatch)
    GitStatusCommand().run(context, argparse.Namespace(all=False))

    assert "No repositories with changes." in capsys.readouterr().out


def make_clone_with_unpushed_commits(origin: Path, clone: Path, commit_count: int) -> None:
    subprocess.check_call(
        ["git", "clone", origin.as_posix(), clone.as_posix()],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    _run_git(clone, "config", "user.email", "test@example.com")
    _run_git(clone, "config", "user.name", "Test User")
    for index in range(commit_count):
        (clone / f"local{index}.txt").write_text("x\n", encoding="utf-8")
        _run_git(clone, "add", f"local{index}.txt")
        _run_git(clone, "commit", "-m", f"local {index}")


def test_unpushed_commit_count(tmp_path: Path) -> None:
    origin = tmp_path / "origin"
    clone = tmp_path / "clone"
    make_repo(origin)
    make_clone_with_unpushed_commits(origin, clone, commit_count=2)

    assert git.unpushed_commit_count(clone) == 2
    assert git.unpushed_commit_count(origin) is None  # no upstream configured


def test_git_status_reports_unpushed_commits_in_clean_repo(tmp_path, monkeypatch, capsys) -> None:
    root = tmp_path / "repositories"
    origin = tmp_path / "origin"
    root.mkdir()
    make_repo(origin)
    make_clone_with_unpushed_commits(origin, root / "deps" / "ahead-repo", commit_count=2)

    context = _context_for(root, monkeypatch)
    GitStatusCommand().run(context, argparse.Namespace(all=False))

    out = capsys.readouterr().out
    assert "deps/ahead-repo" in out
    assert "2 commits not pushed" in out


def test_git_status_reports_branch_without_upstream(tmp_path, monkeypatch, capsys) -> None:
    root = tmp_path / "repositories"
    origin = tmp_path / "origin"
    root.mkdir()
    make_repo(origin)
    repo = root / "deps" / "local-branch-repo"
    make_clone_with_unpushed_commits(origin, repo, commit_count=0)
    _run_git(repo, "switch", "-c", "feature")


    context = _context_for(root, monkeypatch)
    GitStatusCommand().run(context, argparse.Namespace(all=False))

    out = capsys.readouterr().out
    assert "deps/local-branch-repo" in out
    assert "branch has no upstream" in out


def test_git_status_silent_about_detached_head_and_no_remotes(tmp_path, monkeypatch, capsys) -> None:
    root = tmp_path / "repositories"
    origin = tmp_path / "origin"
    root.mkdir()
    make_repo(origin)

    # Dependency checkouts are typically detached at a tag.
    detached = root / "deps" / "detached-repo"
    make_clone_with_unpushed_commits(origin, detached, commit_count=0)
    _run_git(detached, "checkout", "--detach", "HEAD")

    # A repository without remotes has nowhere to push to.
    make_repo(root / "deps" / "no-remote-repo")


    context = _context_for(root, monkeypatch)
    GitStatusCommand().run(context, argparse.Namespace(all=False))

    assert "No repositories with changes." in capsys.readouterr().out
