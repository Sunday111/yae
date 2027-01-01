"""Exercise the installed-style CLI with real Git worktrees and file-only transport."""

import json
from pathlib import Path
import subprocess
import sys

import pytest


URL = "https://github.com/example/math"
KEY = "example/math/main"


def git(directory: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", directory, "-c", "user.name=Fixture", "-c", "user.email=test@example.org", *args],
        text=True,
    ).strip()


def commit(repo: Path, text: str) -> str:
    (repo / "version").write_text(text)
    git(repo, "add", "version")
    git(repo, "commit", "-qm", text)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Exercise owner/repository selectors without allowing Git to contact any remote.
    source = tmp_path / "upstream"
    source.mkdir()
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.setenv("YAE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    monkeypatch.setenv("COLUMNS", "240")
    git(source, "config", "--global", f"url.{source.as_uri()}.insteadOf", URL)
    git(source, "init", "-qb", "main")
    commit(source, "first")
    return source


def yae(root: Path, *args: str, error: str | None = None) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "yae", *args], cwd=root, capture_output=True, text=True, timeout=20,
    )
    output = result.stdout + result.stderr
    assert result.returncode == (1 if error else 0), output
    if error:
        assert "Traceback" not in output and error in output, output
    return result.stdout


def add_project(root: Path, name: str = "game") -> Path:
    member = root / name
    member.mkdir(parents=True)
    (member / "yae_project.json").write_text(json.dumps({"name": name, "cpp": {"standard": "23"}}))
    (member / "yae-support.package.json").write_text("{}")
    (member / "math.module.json").write_text(json.dumps({
        "ModuleType": "GitClone", "GitUrl": URL, "GitTag": "main",
    }))
    if (root / "yae_workspace.json").exists():
        yae(root, "workspace", "add", name)
    else:
        yae(root, "workspace", "create", ".", "--project_dir", name)
    return member / "yae.lock.json"


def test_workspaces_share_objects_but_isolate_local_edits(tmp_path: Path, repo: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    lock = add_project(first)
    initial = git(repo, "rev-parse", "HEAD")
    assert initial in yae(first, "lock", "--dry-run")
    assert not lock.exists()
    yae(first, "lock")
    yae(first, "workspace", "sync")
    second_lock = add_project(second)
    second_lock.write_bytes(lock.read_bytes())
    repo.rename(tmp_path / "away")
    yae(second, "workspace", "sync", "--frozen")

    a, b = first / "deps/math", second / "deps/math"
    common = ("rev-parse", "--path-format=absolute", "--git-common-dir")
    assert git(a, *common) == git(b, *common)
    (a / "version").write_text("local")
    assert (b / "version").read_text() == "first"
    yae(first, "build", "--frozen", error="changes")
    assert not (first / "game/CMakeLists.txt").exists()
    graph = json.loads(yae(second, "metadata", "--frozen"))
    assert graph["repositories"][KEY]["commit"] == initial
    assert graph["modules"]["math"]["path"] == str(b)
    assert graph["modules"]["math"]["kind"] == "GITCLONE"


def test_update_changes_pins_then_sync_protects_edits(tmp_path: Path, repo: Path) -> None:
    root = tmp_path / "workspace"
    lock = add_project(root)
    yae(root, "lock")
    yae(root, "workspace", "sync")
    previous = lock.read_bytes()
    checkout = root / "deps/math"
    initial = git(checkout, "rev-parse", "HEAD")
    new = commit(repo, "second")
    assert new in yae(root, "update", "math", "--dry-run")
    assert lock.read_bytes() == previous
    yae(root, "lock")
    assert lock.read_bytes() == previous
    yae(root, "update", "example/math")
    assert json.loads(lock.read_text())["repositories"][KEY]["commit"] == new
    yae(root, "build", "--frozen", error="workspace sync")
    (checkout / "version").write_text("local")
    yae(root, "workspace", "sync", error="changes")
    assert git(checkout, "rev-parse", "HEAD") == initial
    assert (checkout / "version").read_text() == "local"
    git(checkout, "restore", "version")
    yae(root, "workspace", "sync")
    assert git(checkout, "rev-parse", "HEAD") == new
    assert (checkout / "version").read_text() == "second"


def test_conflicting_members_require_explicit_override(tmp_path: Path, repo: Path) -> None:
    root = tmp_path / "workspace"
    game = add_project(root)
    yae(root, "lock")
    yae(root, "workspace", "sync")
    editor = add_project(root, "editor")
    manifest = editor.parent / "math.module.json"
    alias = "https://github.com/Example/math.git"
    git(repo, "config", "--global", "--add", f"url.{repo.as_uri()}.insteadOf", alias)
    manifest.write_text(manifest.read_text().replace(URL, alias))
    commit(repo, "second")
    yae(root, "update", "--all", "-p", "editor")
    original = game.read_bytes(), editor.read_bytes()
    assert original[0] != original[1]
    checkout = root / "deps/math/version"
    yae(root, "workspace", "sync", error="Conflicting pins")
    assert checkout.read_text() == "first"

    marker = root / "yae_workspace.json"
    config = json.loads(marker.read_text())
    for override, expected in [
        ({"from_project": "editor"}, "second"),
        ({"ref": git(repo, "rev-parse", "HEAD^")}, "first"),
    ]:
        config["overrides"] = {"example/math": override}
        marker.write_text(json.dumps(config))
        yae(root, "workspace", "sync")
        assert checkout.read_text() == expected
        assert (game.read_bytes(), editor.read_bytes()) == original
        yae(root, "build", "--frozen", error="overrides")
        assert json.loads(yae(root, "metadata", "-p", "game"))["overrides"] == config["overrides"]


def test_frozen_build_never_fetches_a_missing_commit(tmp_path: Path, repo: Path) -> None:
    root = tmp_path / "workspace"
    lock = add_project(root)
    pin = {"url": URL, "ref": "main", "commit": git(repo, "rev-parse", "HEAD")}
    lock.write_text(json.dumps({"version": 1, "repositories": {KEY: pin}, "artifacts": {}}))
    # The configured upstream is accessible, but the local object store is cold.
    yae(root, "build", "--frozen", error="offline")
    assert not (root / "deps/math").exists()
    yae(root, "workspace", "sync")
    assert git(root / "deps/math", "rev-parse", "HEAD") == pin["commit"]


def test_online_clone_refreshes_branch_without_moving_first_workspace(tmp_path: Path, repo: Path) -> None:
    (repo / "yae_project.json").write_text('{}')
    git(repo, "add", "yae_project.json")
    original = commit(repo, "project")
    yae(tmp_path, "clone", URL, "--workspace_dir", "one")
    latest = commit(repo, "advanced")
    yae(tmp_path, "clone", URL, "--workspace_dir", "two")
    assert git(tmp_path / "one/math", "rev-parse", "HEAD") == original
    assert git(tmp_path / "two/math", "rev-parse", "HEAD") == latest


def test_explicit_configure_without_active_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import argparse
    from yae.commands import configure
    from yae.commands.base import CommandContext

    member = tmp_path / "game"
    member.mkdir()
    (member / "yae_project.json").write_text("{}")
    (tmp_path / "yae_workspace.json").write_text(json.dumps({"version": 1, "projects": ["game"]}))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(configure, "run_cmake_configure", lambda *args: None)
    args = argparse.Namespace(command="configure", project="game")
    configure.ConfigureCommand().run(CommandContext.from_args(args), args)
    assert not (tmp_path / "compile_commands.json").is_symlink()


def test_workspace_skills_follow_member_worktrees(tmp_path: Path, repo: Path) -> None:
    root = tmp_path / "workspace"
    links = root / ".agents/skills"
    for name in ("one", "two"):
        member = root / name
        skill = member / ".agents/skills" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("See [example](../../../example.md)")
        (member / "example.md").write_text(name)
        (member / "yae_project.json").write_text(json.dumps({"name": name}))
        if name == "one":
            yae(root, "workspace", "create", ".", "--project_dir", name)
        else:
            yae(root, "workspace", "add", name)
        linked = links / name / name / "SKILL.md"
        assert linked.resolve() == skill / "SKILL.md"
        assert (linked.resolve().parent / "../../../example.md").read_text() == name
        assert not (root / "AGENTS.md").exists()
    (root / "one/.agents").rename(root / "one/disabled")
    yae(root, "workspace", "sync")
    assert not (links / "one").is_symlink()
    assert not (root / "AGENTS.md").exists()
    assert (links / "two").is_dir()
    yae(root, "workspace", "remove", ".")
    assert (links / "two").is_symlink()
    yae(root, "workspace", "remove", ".", "--apply")
    assert not (root / "AGENTS.md").exists()
    assert not (links / "two").is_symlink()
    assert (root / "two/.agents/skills/two/SKILL.md").exists()


def test_workspace_skills_preserve_local_files(tmp_path: Path, repo: Path) -> None:
    root = tmp_path / "local"
    member = add_project(root).parent
    (member / ".agents/skills").mkdir(parents=True)
    guide = root / "AGENTS.md"
    guide.write_text("local")
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / ".agents").symlink_to(outside)
    yae(root, "workspace", "sync")
    assert not list(outside.iterdir())
    (root / ".agents").unlink()
    link = root / ".agents/skills/game"
    link.mkdir(parents=True)
    yae(root, "workspace", "sync")
    assert not link.is_symlink()
    link.rmdir()
    yae(root, "workspace", "sync")
    assert link.is_symlink()
    link.unlink()
    link.symlink_to(outside)
    yae(root, "workspace", "remove", ".", "--apply")
    assert link.resolve() == outside
    assert guide.read_text() == "local"


def test_skills_member_keeps_its_dependency_map(tmp_path: Path, repo: Path) -> None:
    root = tmp_path / "workspace"
    member = add_project(root, "skills").parent
    (member / ".agents/skills").mkdir(parents=True)
    yae(root, "lock")
    yae(root, "workspace", "sync")
    link = root / ".agents/skills/skills"
    assert link.resolve() == member / ".agents/skills"
    assert KEY in json.loads((root / ".yae/skills.json").read_text())
    yae(root, "workspace", "remove", ".", "--apply")
    assert not link.is_symlink()


def test_symlinked_skill_state_cannot_claim_local_links(tmp_path: Path, repo: Path) -> None:
    root = tmp_path / "workspace"
    add_project(root)
    link = root / ".agents/skills/game"
    link.parent.mkdir(parents=True)
    link.symlink_to("../../game/.agents/skills")
    outside = tmp_path / "external"
    outside.write_text('{"links": ["game"]}')
    (root / ".yae/skill-links").symlink_to(outside)
    yae(root, "workspace", "sync", error="Unexpected symlink")
    assert link.is_symlink()
