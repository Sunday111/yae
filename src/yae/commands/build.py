from __future__ import annotations

import argparse

from yae.commands.base import Command
from yae.commands.base import CommandContext
from yae.commands.base import add_build_dir_argument
from yae.commands.base import add_project_dir_argument
from yae.commands.base import add_resolution_arguments
from yae.commands.common import get_build_dir
from yae.commands.common import get_default_configuration
from yae.commands.common import run_subprocess
from yae.yae_logging import get_logger


logger = get_logger(__name__)


class BuildCommand(Command):
    name = "build"
    help = "Build CMake targets"
    dependencies = ("configure",)
    wants_log = True

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        add_project_dir_argument(parser, workspace=True)
        add_resolution_arguments(parser)
        add_build_dir_argument(parser)
        parser.add_argument("targets", nargs="*", help="Targets to build instead of default build targets")

    def run(self, context: CommandContext, args: argparse.Namespace) -> None:
        build_dir = get_build_dir(context.build_root, context.build_dir_override)
        targets = self._get_targets(args, context)
        if not targets:
            logger.info("Building default CMake target set")
            run_subprocess(["cmake", "--build", build_dir.as_posix(), "--parallel"])
            return

        run_subprocess(["cmake", "--build", build_dir.as_posix(), "--target", *targets, "--parallel"])

    def _get_targets(self, args: argparse.Namespace, context: CommandContext) -> list[str]:
        targets = getattr(args, "targets", None)
        if targets:
            return targets

        run_target = getattr(args, "run_target", None)
        if run_target:
            return [run_target]

        projects = [context.project_dir()] if context.explicit_project else context.workspace().projects
        defaults = [get_default_configuration(p).get("build_targets", []) for p in projects]
        return list(dict.fromkeys(target for group in defaults for target in group)) if all(defaults) else []
