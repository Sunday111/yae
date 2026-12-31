from __future__ import annotations

import argparse

from yae.commands.base import Command
from yae.commands.base import CommandContext
from yae.commands.base import add_project_dir_argument
from yae.commands.base import add_resolution_arguments
from yae.cmake_project import generate_project_root, generate_module_files
from yae.workspace_build import build_settings, generate_workspace


class GenerateCommand(Command):
    name = "generate"
    help = "Generate CMake project files"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        add_project_dir_argument(parser)
        add_resolution_arguments(parser)

    def run(self, context: CommandContext, args: argparse.Namespace) -> None:
        workspace = context.workspace()
        build_settings(context.build_projects)
        graph = context.workspace_graph
        for project in context.build_projects:
            generate_project_root(context.resolve_project(project))
        generate_module_files(graph)
        generate_workspace(workspace, graph)
