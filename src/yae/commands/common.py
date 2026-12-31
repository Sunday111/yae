from __future__ import annotations

from pathlib import Path
from collections.abc import Mapping
from collections.abc import Sequence
from typing import TextIO
import os
import shutil
import subprocess

from yae import yae_constants
from yae.errors import ProjectError
from yae.local_config import get_default_configuration
from yae.settings import data_dir
from yae.toolchain import generate_toolchain_file
from yae.toolchain import read_default_toolchain_configuration
from yae.workspace import Workspace
from yae.workspace_build import build_settings
from yae.yae_logging import get_logger


logger = get_logger(__name__)
subprocess_logger = get_logger("subprocess")

def command_with_discrete_gpu(command: Sequence[str]) -> tuple[list[str], dict[str, str]]:
    environment = os.environ.copy()
    if shutil.which("prime-run") is not None:
        logger.info("Using prime-run for NVIDIA GPU offload")
        return ["prime-run", *command], environment

    logger.info("Using NVIDIA PRIME environment variables")
    environment.setdefault("__NV_PRIME_RENDER_OFFLOAD", "1")
    environment.setdefault("__GLX_VENDOR_LIBRARY_NAME", "nvidia")
    environment.setdefault("__VK_LAYER_NV_optimus", "NVIDIA_only")
    return list(command), environment


def run_subprocess(
    command: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
) -> None:
    subprocess_logger.info("$ %s", " ".join(command))
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdout=stdout if stdout is not None else subprocess.PIPE,
        stderr=subprocess.PIPE if stdout is not None else subprocess.STDOUT,
        text=True,
    )
    process_output = process.stderr if stdout is not None else process.stdout
    assert process_output is not None
    for line in process_output:
        subprocess_logger.info("%s", line.rstrip())

    return_code = process.wait()
    if return_code != 0:
        raise subprocess.CalledProcessError(return_code, command)


def resolve_project_path(project_dir: Path, value: str) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    return project_dir / path


def resolve_config_value(project_dir: Path, value: object) -> str:
    if not isinstance(value, str):
        return str(value)
    return value.replace("${project_dir}", project_dir.as_posix())


def get_build_dir(project_dir: Path, build_dir_override: Path | None) -> Path:
    if build_dir_override is not None:
        return build_dir_override
    workspace = Workspace.find(project_dir)
    default_configuration = build_settings(workspace.projects) if workspace else get_default_configuration(project_dir)
    root = workspace.root if workspace else project_dir
    return resolve_project_path(root, default_configuration.get("build_dir", yae_constants.DEFAULT_BUILD_DIR_NAME))


def run_cmake_configure(
    project_dir: Path,
    build_dir_override: Path | None,
    extra_cmake_args: list[str],
) -> None:
    workspace = Workspace.find(project_dir)
    source = workspace.root / ".yae" if workspace else project_dir
    default_configuration = build_settings(workspace.projects) if workspace else get_default_configuration(project_dir)
    build_dir = build_dir_override or resolve_project_path(
        workspace.root if workspace else project_dir,
        default_configuration.get("build_dir", yae_constants.DEFAULT_BUILD_DIR_NAME),
    )
    logger.info("Configuring CMake project in %s", build_dir)

    environment = os.environ.copy()
    for name, value in default_configuration.get("environment", {}).items():
        environment[name] = resolve_config_value(project_dir, value)

    command = ["cmake", "-S", source.as_posix(), "-B", build_dir.as_posix()]
    has_cli_generator = any(arg == "-G" or arg.startswith("-G") for arg in extra_cmake_args)
    if not has_cli_generator:
        generator = default_configuration.get("generator") or "Ninja"
        command.extend(["-G", str(generator)])

    definitions = dict(default_configuration.get("cmake_definitions", {}))
    definitions.setdefault("CMAKE_EXPORT_COMPILE_COMMANDS", "ON")
    command.extend(f"-D{name}={resolve_config_value(project_dir, value)}" for name, value in definitions.items())
    toolchain_file: Path | None = None
    has_cmake_toolchain = "CMAKE_TOOLCHAIN_FILE" in definitions or any(
        arg.startswith("-DCMAKE_TOOLCHAIN_FILE=") for arg in extra_cmake_args
    )
    if has_cmake_toolchain:
        if "yae-toolchain" in default_configuration:
            raise ProjectError("yae-toolchain cannot be combined with CMAKE_TOOLCHAIN_FILE")
    else:
        toolchain_configuration = (
            default_configuration["yae-toolchain"]
            if "yae-toolchain" in default_configuration
            else read_default_toolchain_configuration()
        )
        toolchain_file = generate_toolchain_file(toolchain_configuration, data_dir())
        command.append(f"-DCMAKE_TOOLCHAIN_FILE={toolchain_file.as_posix()}")
    _validate_cached_yae_toolchain(build_dir, toolchain_file)
    command.extend(extra_cmake_args)

    run_subprocess(command, env=environment)


def _validate_cached_yae_toolchain(build_dir: Path, toolchain_file: Path | None) -> None:
    cache_file = build_dir / "CMakeCache.txt"
    if not cache_file.is_file():
        return

    cached_toolchain_id: str | None = None
    for line in cache_file.read_text(encoding="utf-8").splitlines():
        if line.startswith("YAE_TOOLCHAIN_ID:INTERNAL="):
            cached_toolchain_id = line.partition("=")[2]
            break

    requested_toolchain_id = toolchain_file.stem if toolchain_file is not None else None
    if cached_toolchain_id != requested_toolchain_id:
        raise ProjectError("yae-toolchain changed; configure a fresh build directory")
