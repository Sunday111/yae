from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from yae.errors import ModuleGraphError
from yae.global_context import GlobalContext
from yae.module import Module, ModuleType


@dataclass(frozen=True)
class ModuleSourcePath:
    local_path: Path
    cmake_path: str


class CMakePathResolver:
    """Express paths relative to the project or a logical checkout, never a machine's layout."""

    def __init__(self, ctx: GlobalContext, members: list[Path] | None = None):
        self.members = members
        self.workspace_checkouts = ctx.checkout_paths if members else {}
        self.project = ctx.root_dir.resolve()
        # Prefer the most specific checkout when resolving a package inside another tree.
        self.checkouts = sorted(
            ((root.resolve(), key) for key, root in ctx.checkout_paths.items()),
            key=lambda pair: (-len(pair[0].parts), pair[1]),
        )
        self.required: dict[Path, set[str | None]] = {}

    @staticmethod
    def variable(key: Path) -> str:
        # CMake allows slash, dot and dash in variable names. Keep keys distinct.
        return "YAE_REPO_" + re.sub(
            r"[^a-zA-Z0-9./+-]", lambda m: f"_{ord(m[0]):x}_", key.as_posix()
        )

    def _repository(self, key: Path, option: str | None) -> str:
        self.required.setdefault(key, set()).add(option)
        return "${" + self.variable(key) + "}"

    def _locate(self, path: Path, option: str | None, *, project_relative: bool = False) -> ModuleSourcePath:
        path = path.resolve()
        for member in self.members or ():
            if path.is_relative_to(member):
                relative = path.relative_to(self.project.parent)
                return ModuleSourcePath(relative, "${YAE_WORKSPACE}/" + relative.as_posix())
        if path.is_relative_to(self.project):
            relative = path.relative_to(self.project)
            if project_relative:
                return ModuleSourcePath(relative, relative.as_posix())
            return ModuleSourcePath(relative, "${CMAKE_CURRENT_SOURCE_DIR}" + self._suffix(relative))
        for checkout, key in self.checkouts:
            if path.is_relative_to(checkout):
                relative = path.relative_to(checkout)
                return ModuleSourcePath(key / relative, self._repository(key, option) + self._suffix(relative))
        raise ModuleGraphError(f"Source directory is not part of the resolved workspace: {path}")

    @staticmethod
    def _suffix(relative: Path) -> str:
        return "/" + relative.as_posix() if relative.parts else ""

    def source_path(self, path: Path, option: str | None = None) -> str:
        return self._locate(path, option).cmake_path

    def module_source_path(self, module: Module) -> ModuleSourcePath:
        if module.module_type == ModuleType.GITCLONE:
            # An omitted GitClone may have no physical checkout at generation time.
            key = module.local_path
            source = self._repository(key, module.build_option)
            # Different logical refs can resolve to the same locked worktree.
            # Keep both keys in the package map but add the source only once.
            if key in self.workspace_checkouts:
                return self._locate(self.workspace_checkouts[key], module.build_option)
            return ModuleSourcePath(key, source)
        return self._locate(module.root_dir, module.directory_option, project_relative=True)
