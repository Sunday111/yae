from __future__ import annotations

import argparse

from yae.commands.base import Command
from yae.commands.base import CommandContext
from yae.commands.base import add_build_dir_argument
from yae.commands.base import add_project_dir_argument
from yae.commands.base import add_resolution_arguments
from yae.commands.common import get_build_dir
from yae.commands.common import run_cmake_configure
from yae.workspace import Workspace, exclusive, publish_database


class ConfigureCommand(Command):
    name = "configure"
    help = "Configure CMake project"
    dependencies = ("generate",)

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        add_project_dir_argument(parser)
        add_resolution_arguments(parser)
        add_build_dir_argument(parser)
        parser.add_argument("cmake_args", nargs=argparse.REMAINDER, help="Additional arguments passed to cmake")

    def run(self, context: CommandContext, args: argparse.Namespace) -> None:
        cmake_args = getattr(args, "cmake_args", [])
        if cmake_args and cmake_args[0] == "--":
            cmake_args = cmake_args[1:]

        project = context.project_dir()
        run_cmake_configure(
            project,
            context.build_dir_override,
            cmake_args,
        )
        if args.command != "profile":
            # A concurrent workspace use may have changed the active member during CMake.
            with exclusive(project.parent):
                workspace = Workspace.find(project.parent)
                if workspace is not None and workspace.config.get("active_project") == project.name:
                    publish_database(project, get_build_dir(project, context.build_dir_override))
