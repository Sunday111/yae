"""Combine independently resolved members into one local CMake project."""

from __future__ import annotations

from copy import copy
from pathlib import Path

from yae.cmake_generator import CMakeGenerator
from yae.cmake_project.root_emitter import emit_root_project
from yae.errors import ProjectError
from yae.local_config import get_default_configuration
from yae.module import Module, ModuleType
from yae.module_registry import ModuleRegistry
from yae.resolver import ResolvedProject
from yae.toolchain import read_default_toolchain_configuration
from yae.workspace import Workspace, write


def build_settings(projects: list[Path]) -> dict:
    settings: dict = {}
    owners: dict[str, Path] = {}

    def require(group: dict, key: str, value: object, project: Path, prefix: str = "") -> None:
        name = prefix + key
        if key in group and group[key] != value:
            raise ProjectError(
                f"Incompatible {name} in {owners[name].name} and {project.name}. "
                "Use matching settings or separate workspaces."
            )
        group[key] = value
        owners[name] = project

    default_toolchain = read_default_toolchain_configuration()
    explicit_toolchain = False
    for project in projects:
        config = get_default_configuration(project)
        require(settings, "generator", config.get("generator") or "Ninja", project)
        require(settings, "build_dir", config.get("build_dir", "build"), project)
        definitions = config.get("cmake_definitions", {})
        if "CMAKE_TOOLCHAIN_FILE" in definitions:
            if "yae-toolchain" in config:
                raise ProjectError("yae-toolchain cannot be combined with CMAKE_TOOLCHAIN_FILE")
            toolchain = None
        else:
            toolchain = config.get("yae-toolchain", default_toolchain)
            explicit_toolchain |= "yae-toolchain" in config
        require(settings, "yae-toolchain", toolchain, project)
        for group in ("cmake_definitions", "environment"):
            for key, value in config.get(group, {}).items():
                if isinstance(value, str):
                    value = value.replace("${project_dir}", project.as_posix())
                    if group == "cmake_definitions" and key == "CMAKE_TOOLCHAIN_FILE":
                        value = (project / value).resolve().as_posix()
                require(settings.setdefault(group, {}), key, value, project, group + ".")
    if not explicit_toolchain:
        settings.pop("yae-toolchain", None)
    return settings


def _effective_options(member: ResolvedProject) -> dict[str, bool]:
    # CMake declares gates before adding subdirectories. Only explicit overrides
    # go into the generated root, so users can still change defaults with -D.
    options = member.context.project_config.build_options.copy()
    for gate in member.module_registry.build_options:
        options.setdefault(gate, True)
    for name in member.module_registry.topological_sort():
        module = member.module_registry.find(name)
        assert module is not None
        if module.should_add_subdirectory and module.module_type != ModuleType.BINARY:
            for key, default in module.cmake_options.items():
                options.setdefault(key, default)
    return options


def _check_clone_aliases(modules: ModuleRegistry, checkouts: dict[Path, Path]) -> None:
    # Only one add_subdirectory is emitted for each physical checkout. A second
    # declaration may select different targets but must describe the same build.
    clones: dict[Path, Module] = {}
    for name in modules.topological_sort():
        module = modules.find(name)
        assert module is not None
        if module.module_type != ModuleType.GITCLONE or not module.should_add_subdirectory:
            continue
        checkout = checkouts.get(module.local_path, module.local_path)
        first = clones.setdefault(checkout, module)
        if first is module:
            continue
        if (first.build_option != module.build_option
                or first.cmake_file_path != module.cmake_file_path
                or first.cmake_options != module.cmake_options
                or first.cmake_exclude_from_all != module.cmake_exclude_from_all
                or [first.root_dir / hook for hook in first.extra_cmake_files]
                != [module.root_dir / hook for hook in module.extra_cmake_files]):
            raise ProjectError(f"Conflicting GitClone settings for {checkout}: {first.name} and {module.name}")


def combine(members: list[ResolvedProject]) -> ResolvedProject:
    first = members[0]
    ctx = copy(first.context)
    ctx.project_config = copy(first.context.project_config)
    config = ctx.project_config
    config.name = "yae_workspace"
    ctx.root_dir = first.context.root_dir.parent / ".yae"
    config.build_options = {}
    ctx.checkout_paths = {}
    modules = ModuleRegistry()
    effective_options = {}
    origins = {}
    packages = {}
    for member in members:
        project = member.context.root_dir
        other = member.context.project_config
        for name in ("cpp_standard", "enable_lto_globally"):
            if getattr(config, name) != getattr(other, name):
                raise ProjectError(f"Incompatible {name} in {first.context.root_dir.name} and {project.name}. "
                                   "Use separate workspaces.")
        for option, value in _effective_options(member).items():
            if effective_options.setdefault(option, value) != value:
                raise ProjectError(f"Incompatible build option {option} in {project}. Use separate workspaces.")
        config.build_options.update(other.build_options)
        for key, path in member.context.checkout_paths.items():
            if ctx.checkout_paths.setdefault(key, path) != path:
                raise ProjectError(f"Conflicting checkout for {key} in {project}")
        for package in member.packages:
            existing = packages.setdefault(package.name, package)
            if existing.root_dir != package.root_dir:
                raise ProjectError(f"Conflicting package {package.name}: {existing.root_dir} and {package.root_dir}")
        for name, origin in member.module_origins.items():
            module = member.module_registry.find(name)
            assert module is not None
            previous = modules.find(name)
            if previous is not None:
                if previous.module_file_path != module.module_file_path:
                    raise ProjectError(f"Conflicting module {name}: {previous.module_file_path} and {module.module_file_path}")
                continue
            modules.add_one(module)
            origins[name] = origin
    _check_clone_aliases(modules, ctx.checkout_paths)
    return ResolvedProject(ctx, list(packages.values()), modules, origins)


def generate_workspace(workspace: Workspace, graph: ResolvedProject) -> None:
    directory = workspace.root / ".yae"
    write(directory / "workspace-map", {
        str(key): str(path.relative_to(workspace.root))
        for key, path in graph.context.checkout_paths.items()
    })
    with CMakeGenerator.output(directory) as generator:
        emit_root_project(generator, graph, members=workspace.projects)
