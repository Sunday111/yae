from __future__ import annotations

import argparse
from rich.console import Console
from rich.table import Table

from yae.commands.base import Command
from yae.commands.base import CommandContext
from yae.commands.base import add_project_dir_argument
from yae.commands.base import add_resolution_arguments
from yae.module import Module
from yae.module import ModuleType
from yae.resolver import ModuleOrigin


_MODULE_TYPE_ABBREVIATIONS = {
    ModuleType.EXECUTABLE: "exe",
    ModuleType.LIBRARY: "lib",
    ModuleType.SHAREDLIBRARY: "shared",
}


class ListCommand(Command):
    name = "list"
    help = "List project modules"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        add_project_dir_argument(parser)
        add_resolution_arguments(parser)

        parser.add_argument("--details", action="store_true", help="Show manifests and effective dependencies")
        filters = parser.add_mutually_exclusive_group()
        filters.add_argument("-e", "--executables", action="store_true", help="List executable modules only")
        filters.add_argument("-l", "--libraries", action="store_true", help="List library modules only")

        origin_filters = parser.add_mutually_exclusive_group()
        origin_filters.add_argument("--local", action="store_true", help="List project modules only")
        origin_filters.add_argument("--support", action="store_true", help="List yae-support modules only")
        origin_filters.add_argument("--external", action="store_true", help="List cloned package modules only")
        origin_filters.add_argument("--all", action="store_true", help="List modules from every origin")
        parser.add_argument("--plain", action="store_true", help="Print machine-readable rows without table formatting")

    def run(self, context: CommandContext, args: argparse.Namespace) -> None:
        if context.explicit_project or len(context.workspace().projects) == 1:
            project = context.project_dir()
            resolved = context.resolve_project(project)
        else:
            resolved = context.workspace_graph
            project = context.workspace().root
        modules = resolved.module_registry
        rows = []
        for name in modules.topological_sort():
            module = modules.find(name)
            if module is not None and self._should_show_module(module, resolved.module_origins[name], args):
                row = (str(name), _MODULE_TYPE_ABBREVIATIONS[module.module_type])
                if args.details:
                    row += (
                        str(module.module_file_path),
                        ", ".join(module.public_dependencies),
                        ", ".join(module.private_dependencies),
                    )
                rows.append(row)
        rows.sort()

        if args.plain:
            print(f"Project: {project}")
            for name, module_type, *details in rows:
                print(f"{name:30} {module_type}", *details)
            return

        table = Table(title=f"YAE Modules / {project.name}")
        table.add_column("Name", style="green")
        table.add_column("Type", style="magenta")
        if args.details:
            for column in ("Manifest", "Public", "Private"):
                table.add_column(column)
        for row in rows:
            table.add_row(*row)
        Console().print(table)

    def _should_show_module(self, module: Module, origin: ModuleOrigin, args: argparse.Namespace) -> bool:
        # GITCLONE and BINARY are fetched external dependencies, not buildable
        # project modules, so they stay out of the listing.
        if module.module_type in (ModuleType.GITCLONE, ModuleType.BINARY):
            return False
        if args.executables:
            if module.module_type != ModuleType.EXECUTABLE:
                return False
        if args.libraries:
            if module.module_type not in (ModuleType.LIBRARY, ModuleType.SHAREDLIBRARY):
                return False

        if args.all:
            return True
        if args.support:
            return origin == ModuleOrigin.SUPPORT
        if args.external:
            return origin == ModuleOrigin.EXTERNAL
        return origin == ModuleOrigin.PROJECT
