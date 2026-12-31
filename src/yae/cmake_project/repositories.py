from __future__ import annotations

from yae.cmake_generator import CMakeGenerator
from yae.cmake_project.paths import CMakePathResolver


# CMake reads the materialized layout at configure time, even for a freshly
# relocated workspace. Only enabled repositories reach the packaging manifest.
_MEMBER_MAP = r'''get_filename_component(YAE_WORKSPACE "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(YAE_PROJECT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}" NAME)
set(YAE_MAP "${YAE_WORKSPACE}/.yae/${YAE_PROJECT_DIRECTORY}.json")'''
_LOOKUP = r'''if(NOT EXISTS "${YAE_MAP}")
    message(FATAL_ERROR "Missing ${YAE_MAP}. Run yae configure to resolve the workspace.")
endif()
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${YAE_MAP}")
file(READ "${YAE_MAP}" YAE_CHECKOUTS)

function(yae_repository variable key)
    string(JSON path ERROR_VARIABLE error GET "${YAE_CHECKOUTS}" "${key}")
    if(error)
        message(FATAL_ERROR "Cannot resolve ${key} in ${YAE_MAP}. Run yae configure. ${error}")
    endif()
    cmake_path(ABSOLUTE_PATH path BASE_DIRECTORY "${YAE_WORKSPACE}" NORMALIZE)
    if(NOT IS_DIRECTORY "${path}")
        message(FATAL_ERROR "Missing checkout ${key} at ${path}. Run yae configure.")
    endif()
    set(${variable} "${path}" PARENT_SCOPE)
    string(REPLACE "\\" "\\\\" escaped "${path}")
    string(REPLACE "\"" "\\\"" escaped "${escaped}")
    string(JSON enabled SET "${YAE_REPOSITORIES}" "${key}" "\"${escaped}\"")
    set(YAE_REPOSITORIES "${enabled}" PARENT_SCOPE)
endfunction()
'''


def emit_repositories(gen: CMakeGenerator, paths: CMakePathResolver) -> None:
    gen.line('set(YAE_REPOSITORIES "{}")')
    if paths.members:
        gen.line('get_filename_component(YAE_WORKSPACE "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)')
    if paths.required:
        if paths.members:
            gen.line('set(YAE_MAP "${CMAKE_CURRENT_SOURCE_DIR}/workspace-map")')
        else:
            gen.line(_MEMBER_MAP)
        gen.line(_LOOKUP)
    for key, gates in sorted(paths.required.items()):
        condition = None if None in gates else " OR ".join(sorted(gate for gate in gates if gate))
        with gen.if_enabled(condition) as block:
            block.line(f'yae_repository({paths.variable(key)} "{key.as_posix()}")')
    gen.line('file(CONFIGURE OUTPUT "${CMAKE_BINARY_DIR}/yae-repositories.json" CONTENT "@YAE_REPOSITORIES@" @ONLY)')
    gen.line()
