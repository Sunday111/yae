from __future__ import annotations

import argparse

from yae.commands.base import Command
from yae.commands.base import CommandContext
from yae.commands.base import add_build_dir_argument
from yae.commands.base import add_workspace_location
from yae.commands.common import get_build_dir
from yae.commands.common import run_subprocess
from yae.errors import ProjectError


class CleanupCommand(Command):
    name = "cleanup"
    help = "Clean generated build outputs for the workspace"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        add_workspace_location(parser)
        add_build_dir_argument(parser)

    def run(self, context: CommandContext, args: argparse.Namespace) -> None:
        if context.explicit_project:
            context.project_dir()
        root = context.build_root
        build = get_build_dir(root, context.build_dir_override).resolve()
        if not build.exists():
            return
        cache = build / "CMakeCache.txt"
        if build == root or cache.is_symlink() or not cache.is_file():
            raise ProjectError(f"Refusing to clean unverified build directory {build}.")
        contents = cache.read_text(encoding="utf-8").splitlines()
        if (
            f"CMAKE_HOME_DIRECTORY:INTERNAL={root / '.yae'}" not in contents
            or f"CMAKE_CACHEFILE_DIR:INTERNAL={build}" not in contents
        ):
            raise ProjectError(f"Build directory {build} does not belong to {root}.")
        run_subprocess(["cmake", "--build", build.as_posix(), "--target", "clean"])
