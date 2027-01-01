from __future__ import annotations

from io import StringIO
from pathlib import Path

from yae import yae_constants
from yae.cmake_generator import CMakeGenerator
from yae.cmake_project.paths import CMakePathResolver
from yae.cmake_project.repositories import emit_repositories
from yae.cmake_project.staging import copy_directories_by_destination
from yae.cmake_project.staging import staging_manifest_relative_path
from yae.errors import ModuleGraphError
from yae.module import CUDA_SUFFIXES
from yae.module import Module
from yae.module import ModuleType
from yae.module_registry import ModuleRegistry
from yae.resolver import ResolvedProject
from yae.system_triple import current_system_triple


def emit_root_project(
    gen: CMakeGenerator, resolved_project: ResolvedProject, *, members: list[Path] | None = None
) -> None:
    ctx = resolved_project.context
    module_registry = resolved_project.module_registry
    path_resolver = CMakePathResolver(ctx, members)

    gen.version_line(*yae_constants.CMAKE_MINIMUM_VERSION)
    gen.line()
    gen.project_line(ctx.project_config.name)
    gen.line()
    gen.define_cpp_standard(ctx.project_config.cpp_standard)
    gen.require_cpp_standard()
    gen.disable_cpp_extensions()
    if _project_has_cuda(module_registry):
        gen.define_cuda_standard(ctx.project_config.cpp_standard)
        gen.require_cuda_standard()
        gen.disable_cuda_extensions()

    _emit_output_directories(gen)

    gen.line()
    for name, enabled in sorted(ctx.project_config.build_options.items()):
        gen.line(f"set({name} {'ON' if enabled else 'OFF'})")
    for name in sorted(module_registry.build_options):
        gen.option(name, True)

    # Collect path uses, including conditional ones, before emitting any lookups.
    body = StringIO()
    _emit_contents(CMakeGenerator(body), resolved_project, path_resolver)
    emit_repositories(gen, path_resolver)
    gen.line(body.getvalue().rstrip("\n"))


def _emit_contents(
    gen: CMakeGenerator, resolved_project: ResolvedProject, path_resolver: CMakePathResolver
) -> None:
    ctx = resolved_project.context
    module_registry = resolved_project.module_registry
    support = path_resolver.source_path(resolved_project.support_package.root_dir)
    gen.line(f'set(YAE_SUPPORT_ROOT "{support}")')
    gen.line('set(YAE_PROJECT_ROOT "${CMAKE_CURRENT_SOURCE_DIR}")')
    gen.line('set(CMAKE_MODULE_PATH "${CMAKE_MODULE_PATH};${YAE_SUPPORT_ROOT}/cmake")')
    gen.line()

    if ctx.project_config.enable_lto_globally is not None:
        gen.include("yae_lto")
        gen.line("enable_lto_globally()" if ctx.project_config.enable_lto_globally else "disable_lto_globally()")

    shared = {}
    for name in module_registry.topological_sort():
        module = module_registry.find(name)
        assert module is not None
        if module.module_type == ModuleType.SHAREDLIBRARY:
            if module.export_prefix in shared:
                other = shared[module.export_prefix]
                raise ModuleGraphError(f"Conflicting export macros for {other.name} and {name}")
            shared[module.export_prefix] = module
    if shared:
        options = {m.build_option for m in shared.values()}
        gate = None if None in options else " OR ".join(sorted(option for option in options if option))
        with gen.if_enabled(gate) as block:
            block.line("set(CMAKE_POSITION_INDEPENDENT_CODE ON)")
            block.line("set(CMAKE_BUILD_RPATH_USE_ORIGIN ON)")

    _emit_staging_reconciliation(gen, resolved_project, path_resolver)

    gen.line()
    gen.line()

    added_subdirs: set[str] = set()
    for module_name in module_registry.topological_sort(directories=True):
        module = module_registry.find(module_name)
        assert module is not None
        with gen.if_enabled(module.directory_option) as block:
            _emit_module(block, module, path_resolver, added_subdirs)
        if module.directory_option:
            gen.line()

    _emit_staging_target_dependencies(gen, module_registry)

    gen.line()
    gen.line("enable_testing()")


def _emit_module(
    gen: CMakeGenerator,
    module: Module,
    path_resolver: CMakePathResolver,
    added_subdirs: set[str],
) -> None:
    # A binary dependency is already unpacked in the shared root; expose its
    # own CMake package here, before any consumer's add_subdirectory, so the
    # imported target is visible to link against. No sources, so nothing else
    # in the loop applies.
    if module.module_type == ModuleType.BINARY:
        _emit_binary_dependency(gen, module, path_resolver)
        return

    module_source_path = path_resolver.module_source_path(module)
    if module_source_path.cmake_path in added_subdirs:
        return

    variable_with_path_to_module = f"YAE_{module.name}_SOURCES"
    if module.module_type == ModuleType.GITCLONE:
        gen.line(f"# {module.git_url} {module.git_tag}")
    gen.line(f"set({variable_with_path_to_module} {module_source_path.cmake_path})")

    if module.should_add_subdirectory:
        for variable_name, variable_value in module.cmake_options.items():
            gen.option(variable_name, variable_value)

        local_cmake_file_path = f"/{module.cmake_file_path}" if module.cmake_file_path else ""
        gen.add_subdirectory(
            f"${{{variable_with_path_to_module}}}{local_cmake_file_path}",
            is_system=True,
            exclude_from_all=module.cmake_exclude_from_all,
            build_directory=f"{yae_constants.GENERATED_MODULES_SUBDIR}/{module_source_path.local_path.as_posix()}",
        )
        gen.line()
        added_subdirs.add(module_source_path.cmake_path)

    if (
        module.module_type == ModuleType.GITCLONE
        or not module.generate_cmake_file
        or not module.should_add_subdirectory
    ):
        for extra_cmake in module.extra_cmake_files:
            module_root = path_resolver.source_path(module.root_dir, module.directory_option)
            gen.include(f"{module_root}/{extra_cmake}.cmake")


def _emit_binary_dependency(gen: CMakeGenerator, module: Module, path_resolver: CMakePathResolver) -> None:
    triple = current_system_triple()
    extract_dir = module.binary_extract_dir(triple)
    cmake_path = path_resolver.source_path(extract_dir, module.build_option)
    gen.line(f"# binary dependency {module.name} ({triple})")
    # NO_DEFAULT_PATH alone still accepts a cached package from a previous checkout.
    gen.line(f"unset({module.find_package_name}_DIR CACHE)")
    gen.line(
        f"find_package({module.find_package_name} CONFIG REQUIRED "
        f"PATHS {cmake_path} NO_DEFAULT_PATH)"
    )
    gen.line()


def _project_has_cuda(module_registry: ModuleRegistry) -> bool:
    return any(
        (module := module_registry.find(module_name)) is not None
        and module.name == module.manifest_name
        and any(path.suffix in CUDA_SUFFIXES for path in module.source_files)
        for module_name in module_registry.topological_sort()
    )


def _emit_staging_reconciliation(
    gen: CMakeGenerator, resolved_project: ResolvedProject, path_resolver: CMakePathResolver
) -> None:
    module_registry = resolved_project.module_registry
    active_owners: list[tuple[str, list[str], str | None]] = []
    for module_name in module_registry.topological_sort():
        module = module_registry.find(module_name)
        if module is None or module.module_type in (ModuleType.GITCLONE, ModuleType.BINARY):
            continue
        if not module.generate_cmake_file or module.name != module.manifest_name:
            continue
        module_source_path = path_resolver.source_path(module.root_dir, module.directory_option)
        for destination, copy_dirs in copy_directories_by_destination(module).items():
            sources = [
                f"{module_source_path}/{copy_dir.relative_to(module.root_dir).as_posix()}"
                for copy_dir in copy_dirs
            ]
            active_owners.append(
                (staging_manifest_relative_path(module, destination).as_posix(), sources, module.directory_option)
            )

    active_owners.sort(key=lambda owner: owner[0])
    gated = any(option for _, _, option in active_owners)
    if gated:
        gen.line('set(YAE_STAGING_ENTRIES "")')
        for manifest, sources, option in active_owners:
            with gen.if_enabled(option) as block:
                block.line(f'list(APPEND YAE_STAGING_ENTRIES --plan-entry "manifest\\t{manifest}")')
                for source in sources:
                    block.line(f'list(APPEND YAE_STAGING_ENTRIES --plan-entry "source\\t{source}")')
    gen.line('set(YAE_STAGING_ROOT "${CMAKE_BINARY_DIR}/.yae-staging")')
    gen.line('set(YAE_STAGING_PLAN "${YAE_STAGING_ROOT}/active-manifests.txt")')
    conditional = not active_owners
    indentation = ""
    if conditional:
        gen.line("file(GLOB_RECURSE YAE_LEGACY_STAGING_MANIFESTS")
        gen.line("    LIST_DIRECTORIES FALSE")
        gen.line('    "${CMAKE_BINARY_DIR}/yae_modules/*_copy_files_*.manifest")')
        gen.line('if(EXISTS "${YAE_STAGING_ROOT}" OR YAE_LEGACY_STAGING_MANIFESTS)')
        indentation = "    "

    gen.line(f"{indentation}find_package(Python3 3.12 REQUIRED COMPONENTS Interpreter)")
    gen.line(f"{indentation}execute_process(")
    gen.line(f"{indentation}    COMMAND ${{Python3_EXECUTABLE}}")
    gen.line(f'{indentation}            "${{YAE_SUPPORT_ROOT}}/scripts/stage_directories.py"')
    gen.line(f"{indentation}            --write-plan")
    gen.line(f'{indentation}            --manifest-root "${{YAE_STAGING_ROOT}}"')
    gen.line(f'{indentation}            --active-manifests "${{YAE_STAGING_PLAN}}"')
    if gated:
        gen.line("            ${YAE_STAGING_ENTRIES}")
    else:
        for manifest, sources, _ in active_owners:
            gen.line(f'            --plan-entry "manifest\\t{manifest}"')
            for source in sources:
                gen.line(f'            --plan-entry "source\\t{source}"')
    gen.line(f"{indentation}    RESULT_VARIABLE YAE_STAGING_PLAN_RESULT")
    gen.line(f"{indentation}    ERROR_VARIABLE YAE_STAGING_PLAN_ERROR)")
    gen.line(f'{indentation}if(NOT YAE_STAGING_PLAN_RESULT EQUAL 0)')
    gen.line(
        f'{indentation}    message(FATAL_ERROR "Failed to publish staging plan: '
        '${YAE_STAGING_PLAN_ERROR}")'
    )
    gen.line(f"{indentation}endif()")
    gen.line(f"{indentation}add_custom_target(yae_reconcile_staging ALL")
    gen.line(
        f'{indentation}    COMMAND ${{Python3_EXECUTABLE}} '
        '"${YAE_SUPPORT_ROOT}/scripts/stage_directories.py"'
    )
    gen.line(f'{indentation}            --reconcile')
    gen.line(f'{indentation}            --destination-root "${{CMAKE_RUNTIME_OUTPUT_DIRECTORY}}"')
    gen.line(f'{indentation}            --manifest-root "${{YAE_STAGING_ROOT}}"')
    gen.line(f'{indentation}            --active-manifests "${{YAE_STAGING_PLAN}}"')
    gen.line(f'{indentation}            --legacy-manifest-root "${{CMAKE_BINARY_DIR}}/yae_modules"')
    gen.line(f'{indentation}    COMMENT "reconcile staged content"')
    gen.line(f"{indentation}    VERBATIM)")

    if conditional:
        gen.line("endif()")


def _emit_staging_target_dependencies(gen: CMakeGenerator, module_registry: ModuleRegistry) -> None:
    for module_name in module_registry.topological_sort():
        module = module_registry.find(module_name)
        if module is None or module.module_type in (ModuleType.GITCLONE, ModuleType.BINARY):
            continue
        gen.line(
            f"if(TARGET yae_reconcile_staging AND TARGET {module.cmake_target_name})"
        )
        gen.line(f"    add_dependencies({module.cmake_target_name} yae_reconcile_staging)")
        gen.line("endif()")


def _emit_output_directories(gen: CMakeGenerator) -> None:
    gen.line("# Set output directories for binaries")
    gen.line(f"set(CMAKE_RUNTIME_OUTPUT_DIRECTORY ${{CMAKE_CURRENT_BINARY_DIR}}/{yae_constants.RUNTIME_OUTPUT_SUBDIR})")
    gen.line("set(CMAKE_RUNTIME_OUTPUT_DIRECTORY_RELEASE ${CMAKE_RUNTIME_OUTPUT_DIRECTORY})")
    gen.line("set(CMAKE_RUNTIME_OUTPUT_DIRECTORY_RELWITHDEBINFO ${CMAKE_RUNTIME_OUTPUT_DIRECTORY})")
    gen.line("set(CMAKE_RUNTIME_OUTPUT_DIRECTORY_MINSIZEREL ${CMAKE_RUNTIME_OUTPUT_DIRECTORY})")
    gen.line("set(CMAKE_RUNTIME_OUTPUT_DIRECTORY_DEBUG ${CMAKE_RUNTIME_OUTPUT_DIRECTORY})")
    gen.line("# Set output directories for archives")
    gen.line(f"set(CMAKE_ARCHIVE_OUTPUT_DIRECTORY ${{CMAKE_CURRENT_BINARY_DIR}}/{yae_constants.ARCHIVE_OUTPUT_SUBDIR})")
    gen.line("set(CMAKE_ARCHIVE_OUTPUT_DIRECTORY_RELEASE ${CMAKE_ARCHIVE_OUTPUT_DIRECTORY})")
    gen.line("set(CMAKE_ARCHIVE_OUTPUT_DIRECTORY_RELWITHDEBINFO ${CMAKE_ARCHIVE_OUTPUT_DIRECTORY})")
    gen.line("set(CMAKE_ARCHIVE_OUTPUT_DIRECTORY_MINSIZEREL ${CMAKE_ARCHIVE_OUTPUT_DIRECTORY})")
    gen.line("set(CMAKE_ARCHIVE_OUTPUT_DIRECTORY_DEBUG ${CMAKE_ARCHIVE_OUTPUT_DIRECTORY})")
    gen.line("# Set output directories for libraries")
    gen.line(f"set(CMAKE_LIBRARY_OUTPUT_DIRECTORY ${{CMAKE_CURRENT_BINARY_DIR}}/{yae_constants.ARCHIVE_OUTPUT_SUBDIR})")
    gen.line("set(CMAKE_LIBRARY_OUTPUT_DIRECTORY_RELEASE ${CMAKE_LIBRARY_OUTPUT_DIRECTORY})")
    gen.line("set(CMAKE_LIBRARY_OUTPUT_DIRECTORY_RELWITHDEBINFO ${CMAKE_LIBRARY_OUTPUT_DIRECTORY})")
    gen.line("set(CMAKE_LIBRARY_OUTPUT_DIRECTORY_MINSIZEREL ${CMAKE_LIBRARY_OUTPUT_DIRECTORY})")
    gen.line("set(CMAKE_LIBRARY_OUTPUT_DIRECTORY_DEBUG ${CMAKE_LIBRARY_OUTPUT_DIRECTORY})")
