from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Sequence

from yae import yae_constants
from yae.errors import ProjectError
from yae.resolver import ResolvedProject
from yae.workspace import Workspace


def _resolved_path(value: str | Path | None) -> Path | None:
    return Path(value).expanduser().resolve() if value else None


@dataclass
class CommandContext:
    """Workspace selection and resolution cache for a command and its dependencies."""

    _project_dir_override: Path | None = None
    _project_name: str | None = None
    build_dir_override: Path | None = None
    locked: bool = False
    offline: bool = False
    _workspace: Workspace | None = None
    _resolution_cache: dict[Path, ResolvedProject] = field(default_factory=dict, init=False)

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> CommandContext:
        frozen = getattr(args, "frozen", False)
        return cls(
            _project_dir_override=_resolved_path(getattr(args, "project_dir", None)),
            _project_name=getattr(args, "project", None),
            build_dir_override=_resolved_path(getattr(args, "build_dir", None)),
            locked=frozen or getattr(args, "locked", False),
            offline=frozen or getattr(args, "offline", False),
        )

    def log_project_dir(self) -> Path:
        return self._project_dir_override or Path.cwd().resolve()

    def workspace(self) -> Workspace:
        if self._workspace is None:
            self._workspace = Workspace.find(self.log_project_dir())
        if self._workspace is None:
            raise ProjectError(f"No YAE workspace found at or above {self.log_project_dir()}.")
        return self._workspace

    @property
    def explicit_project(self) -> bool:
        return self._project_dir_override is not None or self._project_name is not None

    @cached_property
    def workspace_graph(self) -> ResolvedProject:
        from yae.workspace_build import combine

        return combine([self.resolve_project(p) for p in self.build_projects])

    @staticmethod
    def _check_project(path: Path) -> Path:
        config = path / yae_constants.PROJECT_CONFIG_FILE_NAME
        if not config.is_file():
            raise ProjectError(f"Missing workspace project configuration {config}.")
        return path

    def project_dir(self) -> Path:
        workspace = self.workspace()
        if self._project_dir_override is not None:
            if self._project_dir_override not in workspace.projects:
                raise ProjectError(f"{self._project_dir_override} is not registered in {workspace.root}.")
            return self._check_project(self._project_dir_override)
        if self._project_name is not None:
            for path in workspace.projects:
                if path.name == self._project_name:
                    return self._check_project(path)
            raise ProjectError(f"Unknown workspace project {self._project_name!r} in {workspace.root}.")
        members = workspace.projects
        if len(members) == 1:
            return self._check_project(members[0])
        cwd = Path.cwd().resolve()
        for member in members:
            if cwd.is_relative_to(member):
                return self._check_project(member)
        raise ProjectError("Select a workspace member with -p NAME or run from its directory.")

    @cached_property
    def build_projects(self) -> list[Path]:
        if self.explicit_project:
            self.project_dir()
        projects = self.workspace().projects
        if not projects:
            raise ProjectError("The workspace has no registered projects.")
        return [self._check_project(p) for p in projects]

    @property
    def build_root(self) -> Path:
        return self.workspace().root

    def set_build_dir(self, build_dir: Path) -> None:
        self.build_dir_override = build_dir.resolve()

    def resolve_project(self, project_dir: Path) -> ResolvedProject:
        from yae.resolution import resolve_member

        key = project_dir.resolve()
        if key not in self._resolution_cache:
            self._resolution_cache[key] = resolve_member(key, locked=self.locked, offline=self.offline)
        return self._resolution_cache[key]


class Command:
    name: str
    help: str
    dependencies: Sequence[str] = ()
    # Whether a run of this command is worth keeping a log of. Set on the ones
    # that do real work in a project; a command that only inspects or reports
    # has nothing worth reading back afterwards.
    wants_log: bool = False

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        pass

    def validate(self, context: CommandContext, args: argparse.Namespace) -> None:
        """Checked before this command's dependencies run. Raise SystemExit to abort early."""

    def run(self, context: CommandContext, args: argparse.Namespace) -> None:
        raise NotImplementedError


def add_project_dir_argument(parser: argparse.ArgumentParser, *, workspace: bool = False) -> None:
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("-p", "--project", metavar="NAME", help="Select a workspace project by directory name")
    selection.add_argument("--project_dir", type=Path, help="Path to a registered workspace project")
    if workspace:
        selection.add_argument("--workspace", action="store_true", help="Process every registered project")


def add_workspace_location(parser: argparse.ArgumentParser) -> None:
    # Do not accept --project as an abbreviation for --project_dir.
    parser.allow_abbrev = False
    parser.add_argument(
        "--project_dir", type=Path,
        help="Locate the workspace from a registered member path. The command affects the entire workspace.",
    )


def add_build_dir_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--build_dir", type=Path, help="Override build directory")


def add_resolution_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--locked", action="store_true", help="Require an up-to-date lockfile")
    parser.add_argument("--offline", action="store_true", help="Resolve dependencies without network access")
    parser.add_argument("--frozen", action="store_true", help="Combine --locked and --offline")
