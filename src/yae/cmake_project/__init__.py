from __future__ import annotations

from pathlib import Path

from yae.cmake_generator import CMakeGenerator
from yae.cmake_project.module_emitter import emit_module_cmake_file
from yae.cmake_project.root_emitter import emit_root_project
from yae.module import ModuleType
from yae.resolver import ResolvedProject
from yae.resolver import resolve_project


def generate_project_files(
    project_dir: Path,
    resolved_project: ResolvedProject | None = None,
) -> None:
    if resolved_project is None:
        resolved_project = resolve_project(project_dir)
    generate_project_root(resolved_project)
    generate_module_files(resolved_project)


def generate_project_root(project: ResolvedProject) -> None:
    with CMakeGenerator.output(project.context.root_dir) as gen:
        emit_root_project(gen, project)


def generate_module_files(project: ResolvedProject) -> None:
    module_registry = project.module_registry
    for module in (module_registry.find(module_name) for module_name in module_registry.topological_sort()):
        if module is None:
            continue
        # GITCLONE and BINARY modules bring their own CMake (a cloned source tree
        # or an unpacked SDK's config package), so yae generates none for them.
        if module.module_type in (ModuleType.GITCLONE, ModuleType.BINARY):
            continue
        if not module.generate_cmake_file or module.name != module.manifest_name:
            continue
        emit_module_cmake_file(module, module_registry)
