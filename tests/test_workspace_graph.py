import json
from pathlib import Path
import subprocess

import pytest

from yae.errors import ProjectError
from yae.repository_fetcher import RepositoryFetcher
from yae.resolver import ResolvedProject, resolve_project
from yae.workspace import Workspace
from yae.workspace_build import combine, generate_workspace


def member(root: Path, name: str, *, ref: str = "main", options: dict | None = None,
           **declaration) -> ResolvedProject:
    project = root / name
    project.mkdir()
    (project / "yae_project.json").write_text(json.dumps({
        "name": name, "cpp": {"standard": "20"}, "build_options": options or {},
    }))
    (project / f"{name}.package.json").write_text("{}")
    (project / f"{name}.module.json").write_text(json.dumps({
        "ModuleType": "GitClone", "GitUrl": "https://github.com/example/vendor",
        "GitTag": ref, "TargetName": f"vendor_{name}", **declaration,
    }))
    support = root / "deps/yae-support"
    support.mkdir(parents=True, exist_ok=True)
    (support / "yae-support.package.json").write_text("{}")
    vendor = root / "deps/vendor"
    vendor.mkdir(exist_ok=True)
    provider = RepositoryFetcher()
    provider.paths[Path("Sunday111/yae-support/main")] = support
    if options is None or options.get(declaration.get("BuildOption"), True):
        provider.paths[Path("example/vendor") / ref] = vendor
    return resolve_project(project, provider)


@pytest.mark.parametrize("config", [
    {"BuildOption": "WITH_VENDOR"},
    {"CMakeOptions": {"WITH_VENDOR": True}},
])
def test_implicit_defaults_cannot_be_overridden_by_another_member(tmp_path: Path, config: dict) -> None:
    first = member(tmp_path, "first", options={"WITH_VENDOR": False}, **config)
    second = member(tmp_path, "second", **config)
    for pair in ([first, second], [second, first]):
        with pytest.raises(ProjectError, match="Incompatible build option WITH_VENDOR"):
            combine(pair)


@pytest.mark.parametrize("config", [
    {"BuildOption": "WITH_VENDOR"},
    {"CMakeOptions": {"WITH_VENDOR": False}},
    {"CMakeFilePath": "other"},
    {"CMakeExcludeFromAll": True},
    {"ExtraCMakeFiles": ["hook"]},
])
def test_incompatible_clone_aliases_are_rejected(tmp_path: Path, config: dict) -> None:
    first = member(tmp_path, "first", **config)
    second = member(tmp_path, "second")
    for pair in ([first, second], [second, first]):
        with pytest.raises(ProjectError, match="Conflicting GitClone settings"):
            combine(pair)


@pytest.mark.parametrize("ref", ["main", "release"])
def test_aliases_preserve_logical_keys_and_configure_checkout_once(tmp_path: Path, ref: str) -> None:
    projects = ["first", "second"]
    ws = Workspace(tmp_path, {"version": 1, "projects": projects})
    first = member(tmp_path, "first", BuildOption="WITH_VENDOR")
    second = member(tmp_path, "second", ref=ref, BuildOption="WITH_VENDOR")
    (tmp_path / "deps/vendor/CMakeLists.txt").write_text(
        "add_library(vendor_first INTERFACE)\nadd_library(vendor_second INTERFACE)\n"
    )
    generate_workspace(ws, combine([first, second]))
    build = tmp_path / "build"
    subprocess.run(["cmake", "-S", tmp_path / ".yae", "-B", build], check=True)
    manifest = json.loads((build / "yae-repositories.json").read_text())
    assert manifest["example/vendor/main"] == manifest[f"example/vendor/{ref}"]
    subprocess.run(["cmake", "-S", tmp_path / ".yae", "-B", build, "-DWITH_VENDOR=OFF"], check=True)
    assert not any("vendor" in key for key in json.loads((build / "yae-repositories.json").read_text()))
