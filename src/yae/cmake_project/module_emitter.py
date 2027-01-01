from __future__ import annotations

from itertools import groupby
from pathlib import Path
from typing import Iterable

from yae import yae_constants
from yae.cmake_generator import CMakeGenerator
from yae.cmake_project.staging import copy_directories_by_destination
from yae.cmake_project.staging import copy_target_name
from yae.cmake_project.staging import staging_manifest_relative_path
from yae.errors import ModuleGraphError
from yae.module import CPP_SUFFIXES
from yae.module import CUDA_SUFFIXES
from yae.module import Module
from yae.module import ModuleType
from yae.module_registry import ModuleRegistry


def emit_copy_target(gen: CMakeGenerator, module: Module) -> None:
    """Emits the step that stages this module's directories next to the built binary.

    Per module, so that building a target stages the content of that target and what it
    links, and nothing else - a module outside the build leaves the output directory
    alone. The manifest is what lets the module remove its own stale files without
    touching the ones another module staged into the same place.
    """

    copy_dirs_by_destination = copy_directories_by_destination(module)
    if not copy_dirs_by_destination:
        return

    target = copy_target_name(module)
    gen.line(f"add_custom_target({target} ALL")
    for destination, copy_dirs in copy_dirs_by_destination.items():
        gen.line('    COMMAND ${Python3_EXECUTABLE} "${YAE_SUPPORT_ROOT}/scripts/stage_directories.py"')
        gen.line(f'            --destination "${{CMAKE_RUNTIME_OUTPUT_DIRECTORY}}/{destination}"')
        gen.line('            --destination-root "${CMAKE_RUNTIME_OUTPUT_DIRECTORY}"')
        for copy_dir in copy_dirs:
            relative_dir = copy_dir.relative_to(module.root_dir).as_posix()
            gen.line(f'            --source "${{CMAKE_CURRENT_SOURCE_DIR}}/{relative_dir}"')
        manifest_path = staging_manifest_relative_path(module, destination).as_posix()
        gen.line(f'            --manifest "${{YAE_STAGING_ROOT}}/{manifest_path}"')
        gen.line('            --active-manifests "${YAE_STAGING_PLAN}"')
    gen.line(f'    COMMENT "stage content of {module.cmake_target_name}"')
    gen.line("    VERBATIM)")
    gen.line(f"add_dependencies({target} yae_reconcile_staging)")
    for variant in module.variants:
        with gen.if_enabled(variant.build_option if module.multi_target else None) as block:
            block.line(f"add_dependencies({variant.cmake_target_name} {target})")


def emit_module_cmake_file(module: Module, module_registry: ModuleRegistry) -> None:
    with CMakeGenerator.output(module.root_dir) as gen:
        gen.version_line(*yae_constants.CMAKE_MINIMUM_VERSION)

        if module.multi_target:
            gen.line('file(GLOB_RECURSE module_source_files CONFIGURE_DEPENDS "*.cpp" "*.hpp" "*.cu")')
            gen.line('set(cuda_sources ${module_source_files})')
            gen.line('list(FILTER cuda_sources INCLUDE REGEX "[.]cu$")')
            with gen.if_enabled("cuda_sources") as block:
                block.line("enable_language(CUDA)")
        else:
            rel_sources = sorted(path.relative_to(module.root_dir) for path in module.source_files)
            if any(path.suffix in CUDA_SUFFIXES for path in rel_sources):
                gen.line("enable_language(CUDA)")

        gen.include("set_compiler_options")
        shared = [m for m in module.variants if m.module_type == ModuleType.SHAREDLIBRARY]
        if shared:
            gen.include("GenerateExportHeader")
            gen.line('set(export_dir "${CMAKE_CURRENT_BINARY_DIR}/include")')
            for library in shared:
                if library.build_option and module.multi_target:
                    with gen.if_enabled(f"NOT {library.build_option}") as block:
                        fallback = f"yae_export::{library.name}"
                        block.line(f"add_library({fallback} STATIC IMPORTED)")
                        _emit_export_header(block, library, fallback)
        if any(m.specifies_lto for m in module.variants):
            gen.include("yae_lto")
        if any(m.module_type == ModuleType.EXECUTABLE and m.compress_debug_info for m in module.variants):
            gen.include("yae_debug_info_compression")

        if module.multi_target:
            gen.line('set(compiled_sources ${module_source_files})')
            gen.line('list(FILTER compiled_sources INCLUDE REGEX "[.](cpp|cu)$")')
            for variant in module.variants:
                with gen.if_enabled(variant.build_option) as block:
                    if variant.module_type == ModuleType.LIBRARY:
                        with block.if_enabled("compiled_sources") as compiled:
                            _emit_target(compiled, variant, module_registry, True)
                        with block.if_enabled("NOT compiled_sources") as headers:
                            _emit_target(headers, variant, module_registry, False)
                    else:
                        _emit_target(block, variant, module_registry, True)
            _emit_hooks(gen, module)
        else:
            gen.make_paths_list_variable("module_source_files", rel_sources)
            _emit_target(gen, module, module_registry, any(path.suffix in CPP_SUFFIXES for path in rel_sources))
        emit_copy_target(gen, module)


def _emit_export_header(gen: CMakeGenerator, module: Module, target: str) -> None:
    prefix = module.export_prefix
    gen.line(f"generate_export_header({target} BASE_NAME {prefix}")
    gen.line(f'    EXPORT_FILE_NAME "${{export_dir}}/{module.name}/export.hpp"')
    gen.line(f"    EXPORT_MACRO_NAME {prefix}_API STATIC_DEFINE {prefix}_STATIC)")


def _emit_hooks(gen: CMakeGenerator, module: Module) -> None:
    if module.multi_target:
        for variant in module.variants:
            with gen.if_enabled(variant.build_option) as block:
                block.line(
                    f'set_property(TARGET {variant.name} PROPERTY YAE_MANIFEST '
                    f'"${{CMAKE_CURRENT_SOURCE_DIR}}/{module.module_file_path.name}")'
                )
    for extra_cmake in module.extra_cmake_files:
        gen.include(f"${{CMAKE_CURRENT_SOURCE_DIR}}/{extra_cmake}.cmake")


def _emit_target(gen: CMakeGenerator, module: Module, module_registry: ModuleRegistry, has_cpp_files: bool) -> None:
    src_var_name = "module_source_files"
    is_interface_library = False
    if module.module_type == ModuleType.LIBRARY:
        lib_type = "STATIC"
        if not has_cpp_files:
            lib_type = "INTERFACE"
            is_interface_library = True
        gen.add_library(module.name, lib_type, src_var_name)
    elif module.module_type == ModuleType.SHAREDLIBRARY:
        gen.add_library(module.name, "SHARED", src_var_name)
        gen.line(f"set_target_properties({module.name} PROPERTIES")
        gen.line("    C_VISIBILITY_PRESET hidden CXX_VISIBILITY_PRESET hidden CUDA_VISIBILITY_PRESET hidden")
        gen.line("    VISIBILITY_INLINES_HIDDEN ON)")
        with gen.if_enabled('CMAKE_SYSTEM_NAME STREQUAL "Linux"') as linux:
            linux.line(f'target_link_options({module.name} PRIVATE "LINKER:--exclude-libs,ALL")')
        _emit_export_header(gen, module, module.name)
    elif module.module_type == ModuleType.EXECUTABLE:
        if not has_cpp_files:
            raise ModuleGraphError(f"Executable module '{module.name}' has no .cpp source files")
        gen.add_executable(module.name, src_var_name)
    else:
        raise ModuleGraphError(f"Unhandled module type: {module.module_type}")

    public_access = "PUBLIC"
    private_access = "PRIVATE"
    if is_interface_library:
        public_access = "INTERFACE"
        private_access = public_access

    exports = [m for m in module.variants if m.module_type == ModuleType.SHAREDLIBRARY]
    if exports:
        gen.line(f'target_include_directories({module.name} {public_access} "${{export_dir}}")')
        for library in exports:
            if module.module_type == ModuleType.LIBRARY:
                gen.line(f"target_compile_definitions({module.name} {public_access} {library.export_prefix}_STATIC)")

    if module.shared_cpp_runtime:
        gen.line(f"set_property(TARGET {module.name} PROPERTY YAE_SHARED_CPP_RUNTIME ON)")
    gen.line(f"set_generic_compiler_options({module.name} {private_access})")
    # A shared module can also be built from a previously generated root.
    options = {
        dependency.build_option
        for name in module.all_dependencies
        if (dependency := module_registry.find(name)) and dependency.build_option
    }
    for option in sorted(options):
        gen.option(option, True)
    _emit_links(gen, module, public_access, "PUBLIC", module.public_dependencies, module_registry)
    _emit_links(gen, module, private_access, "PRIVATE", module.private_dependencies, module_registry)
    gen.target_include_directories(module.name, public_access, [Path("code/public")])
    gen.target_include_directories(module.name, private_access, [Path("code/private")])

    if module.module_type == ModuleType.EXECUTABLE and module.compress_debug_info:
        gen.line(f"enable_debug_info_compression_for({module.name})")
    if not module.multi_target:
        _emit_hooks(gen, module)

    if module.specifies_lto:
        if module.enable_lto:
            gen.line(f"enable_lto_for({module.name})")
        else:
            gen.line(f"disable_lto_for({module.name})")

    if module.enable_testing:
        gen.line("enable_testing()")
        gen.include("GoogleTest")
        gen.line(f"gtest_discover_tests({module.name})")


def _emit_links(
    gen: CMakeGenerator, target: Module, access: str, scope: str, dependencies: Iterable[str], registry: ModuleRegistry
) -> None:
    def resolve(name: str) -> Module:
        module = registry.find(name)
        if module is None:
            raise ModuleGraphError(f"Unknown module dependency {name}")
        return module

    prop = f"YAE_{scope}_DEPENDENCIES"
    if target.multi_target:
        gen.line(f'set_property(TARGET {target.name} PROPERTY {prop} "")')
    for option, group in groupby(map(resolve, dependencies), key=lambda module: module.build_option):
        members = list(group)
        targets = [name for module in members for name in module.cmake_modular_targets or [module.cmake_target_name]]
        with gen.if_enabled(option) as block:
            block.target_link_libraries(target.name, access, targets)
            if target.multi_target:
                names = ";".join(member.name for member in members)
                block.line(f'set_property(TARGET {target.name} APPEND PROPERTY {prop} "{names}")')
