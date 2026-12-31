from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from yae import cli
from yae.cli import create_parser
from yae.commands import create_commands
from yae.commands.base import CommandContext
from yae.commands.build import BuildCommand
from yae.commands.cleanup import CleanupCommand
from yae.resolver import resolve_project
from yae.commands.configure import ConfigureCommand
from yae.commands.run import RunCommand
from yae.errors import ProjectError


def context_for(project_dir: Path | None = None) -> CommandContext:
    return CommandContext.from_args(argparse.Namespace(project_dir=project_dir))


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def write_project_with_local_support(project_dir: Path) -> None:
    """Builds a project that declares its own local `yae-support` package so
    resolving it never needs a network fetch."""
    write_json(
        project_dir / "yae_project.json",
        {"name": "TestProject", "cpp": {"standard": "20"}},
    )
    write_json(project_dir / "yae-support.package.json", {"modules_dir": "support_modules"})
    (project_dir / "support_modules").mkdir(parents=True, exist_ok=True)

    write_json(project_dir / "app.package.json", {"modules_dir": "src"})
    write_json(
        project_dir / "src" / "app" / "app.module.json",
        {"ModuleType": "Executable", "Dependencies": {"Public": [], "Private": ["applib"]}},
    )
    write_json(
        project_dir / "src" / "applib" / "applib.module.json",
        {"ModuleType": "Library", "Dependencies": {"Public": [], "Private": []}},
    )


def workspace(root: Path, *projects: str) -> None:
    write_json(root / "yae_workspace.json", {
        "version": 1, "projects": list(projects), "overrides": {},
    })
    for member in projects:
        write_project_with_local_support(root / member)
        write_json(root / member / "yae.lock.json", {"version": 1, "repositories": {}})


def test_infer_member_from_directory_unless_overridden(tmp_path: Path, monkeypatch) -> None:
    workspace(tmp_path, "first", "second")
    second = tmp_path / "second"
    monkeypatch.chdir(second / "src")
    monkeypatch.setenv("YAE_PROJECT_DIR", str(second))
    monkeypatch.setenv("YAE_CLONED_REPOSITORIES_DIR", str(second))
    parser = create_parser(create_commands())
    context = CommandContext.from_args(parser.parse_args(["build"]))
    assert context.project_dir() == second
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ProjectError, match="-p NAME"):
        context_for().project_dir()
    for selector in ("-p", "--project"):
        args = parser.parse_args(["list", selector, "second", "--all"])
        assert CommandContext.from_args(args).project_dir() == second
    monkeypatch.chdir(tmp_path.parent)
    assert context_for(second).project_dir() == second


def test_reject_unregistered_and_standalone_projects(tmp_path: Path, monkeypatch) -> None:
    write_project_with_local_support(tmp_path / "other")
    with pytest.raises(ProjectError, match="workspace"):
        context_for(tmp_path / "other").project_dir()
    workspace(tmp_path, "first")
    with pytest.raises(ProjectError, match="not registered"):
        context_for(tmp_path / "other").project_dir()
    monkeypatch.chdir(tmp_path)
    (tmp_path / "first").rename(tmp_path / "moved")
    with pytest.raises(ProjectError, match="Missing workspace project"):
        _ = context_for().build_projects
    assert not (tmp_path / "first").exists()
    with pytest.raises(ProjectError, match="Unknown workspace project"):
        CommandContext.from_args(argparse.Namespace(project="other")).project_dir()


@pytest.mark.parametrize("option,locked,offline", [
    ("--locked", True, False), ("--offline", False, True), ("--frozen", True, True),
])
def test_member_resolution_is_cached(tmp_path, monkeypatch, option, locked, offline) -> None:
    workspace(tmp_path, "app")
    args = create_parser(create_commands()).parse_args(["build", "--project_dir", str(tmp_path / "app"), option])
    context = CommandContext.from_args(args)
    calls = []

    def resolve(path, **options):
        calls.append((path, options))
        return object()

    monkeypatch.setattr("yae.resolution.resolve_member", resolve)
    assert context.resolve_project(context.project_dir()) is context.resolve_project(context.project_dir())
    assert calls == [(tmp_path / "app", {"locked": locked, "offline": offline})]


@pytest.mark.parametrize("command", ["build", "test"])
def test_workspace_uses_one_invocation(tmp_path, monkeypatch, command) -> None:
    workspace(tmp_path, "first", "second")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["yae", command, "--workspace", "--frozen"])
    calls = []
    monkeypatch.setattr(cli, "configure_logging", lambda **kwargs: None)
    monkeypatch.setattr(cli, "run_commands", lambda plan, context, args: calls.append(
        (context.build_root, context.locked, context.offline, [step.name for step in plan])
    ))
    cli.main()
    assert calls == [(tmp_path, True, True, ["generate", "configure", command])]


def test_cli_rejects_conflicting_selectors_and_legacy_clone_path() -> None:
    parser = create_parser(create_commands())
    for flags in (["-p", "app", "--workspace"], ["--project", "app", "--project_dir", "."],
                  ["--cloned_repositories_dir", "/tmp/repos"]):
        with pytest.raises(SystemExit):
            parser.parse_args(["build", *flags])


def test_publish_shared_database_after_configuring_any_member(tmp_path, monkeypatch) -> None:
    workspace(tmp_path, "first", "second")
    calls = []
    monkeypatch.setattr("yae.commands.configure.run_cmake_configure", lambda *args: None)
    monkeypatch.setattr("yae.commands.configure.publish_database", lambda *args: calls.append(args))
    for command, member in [("configure", "second"), ("profile", "first"), ("build", "first")]:
        ConfigureCommand().run(context_for(tmp_path / member), argparse.Namespace(command=command))
    assert calls == [(tmp_path, tmp_path / "build")] * 2


def test_cleanup_requires_matching_cmake_cache(tmp_path, monkeypatch) -> None:
    workspace(tmp_path, "app")
    project = tmp_path / "app"
    build = tmp_path / "build"
    build.mkdir()
    cache = build / "CMakeCache.txt"
    calls = []
    monkeypatch.setattr("yae.commands.cleanup.run_subprocess", calls.append)
    context = context_for(project)
    cache.write_text(f"CMAKE_HOME_DIRECTORY:INTERNAL={tmp_path}\nCMAKE_CACHEFILE_DIR:INTERNAL={build}\n")
    with pytest.raises(ProjectError):
        CleanupCommand().run(context, argparse.Namespace())
    assert not calls
    cache.write_text(f"CMAKE_HOME_DIRECTORY:INTERNAL={tmp_path / '.yae'}\nCMAKE_CACHEFILE_DIR:INTERNAL={build}\n")
    CleanupCommand().run(context, argparse.Namespace())
    assert calls == [["cmake", "--build", str(build), "--target", "clean"]]


def test_find_executable_module_returns_executable(tmp_path: Path) -> None:
    project_dir = tmp_path / "project"
    write_project_with_local_support(project_dir)

    module = resolve_project(project_dir).module_registry.find("app")

    assert module is not None
    assert module.name == "app"


def test_run_validation_builds_the_configured_run_target(tmp_path: Path) -> None:
    project_dir = tmp_path / "project"
    workspace(tmp_path, "project")
    project_config = json.loads((project_dir / "yae_project.json").read_text(encoding="utf-8"))
    project_config["default_configuration"] = {"run_target": "app", "build_targets": ["applib"]}
    write_json(project_dir / "yae_project.json", project_config)
    commands = create_commands()
    parser = create_parser(commands)
    args = parser.parse_args(["run", "--project_dir", project_dir.as_posix(), "--", "--example"])
    command = next(command for command in commands if command.name == "run")
    assert isinstance(command, RunCommand)

    command.validate(context_for(project_dir), args)

    assert args.run_target == "app"
    assert args.app_args == ["--example"]
    assert BuildCommand()._get_targets(args, context_for(project_dir)) == ["app"]

    command._normalize_target_and_app_arguments(args)
    assert args.run_target == "app"


def test_library_has_project_origin(tmp_path: Path) -> None:
    project_dir = tmp_path / "project"
    write_project_with_local_support(project_dir)

    assert resolve_project(project_dir).module_origins["applib"].value == "project"


def test_find_executable_module_returns_none_for_unknown_name(tmp_path: Path) -> None:
    project_dir = tmp_path / "project"
    write_project_with_local_support(project_dir)

    assert resolve_project(project_dir).module_registry.find("does-not-exist") is None


def test_build_collects_defaults_once_and_honours_selector(tmp_path, monkeypatch) -> None:
    workspace(tmp_path, "first", "second")
    monkeypatch.chdir(tmp_path)
    for name in ("first", "second"):
        write_json(tmp_path / name / "local-config.json", {"build_targets": [name, "shared"]})
    parser = create_parser(create_commands())
    for flags, expected in [
        ([], ["first", "shared", "second"]),
        (["-p", "second"], ["second", "shared"]),
        (["custom"], ["custom"]),
    ]:
        args = parser.parse_args(["build", *flags])
        assert BuildCommand()._get_targets(args, CommandContext.from_args(args)) == expected


def test_workspace_use_is_retired() -> None:
    with pytest.raises(SystemExit):
        create_parser(create_commands()).parse_args(["workspace", "use", "first"])


@pytest.mark.parametrize("command", ["test", "cleanup"])
def test_workspace_commands_reject_member_selection(tmp_path, monkeypatch, command) -> None:
    root = tmp_path / "ws"
    workspace(root, "first", "second")
    monkeypatch.chdir(tmp_path)
    parser = create_parser(create_commands())
    for flag in ("-p", "--project"):
        with pytest.raises(SystemExit):
            parser.parse_args([command, flag, "first"])
    args = parser.parse_args([command, "--project_dir", str(root / "first")])
    context = CommandContext.from_args(args)
    assert context.build_root == root
    assert context.build_projects == [root / "first", root / "second"]
