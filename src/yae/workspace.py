from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import tempfile
from typing import Iterator

from yae.errors import ProjectError
from yae.settings import data_dir

MARKER = "yae_workspace.json"


def read(path: Path) -> dict:
    try:
        obj = json.loads(path.read_text())
    except (ValueError, OSError) as error:
        raise ProjectError(f"Cannot read {path}: {error}") from error
    if not isinstance(obj, dict):
        raise ProjectError(f"Expected an object in {path}")
    return obj


def write(path: Path, data: dict) -> None:
    body = json.dumps(data, indent=2, sort_keys=True) + "\n"
    if path.is_symlink():
        raise ProjectError(f"Unexpected symlink at {path}")
    if path.is_file() and path.read_text() == body:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        tmp.write(body)
    os.replace(tmp.name, path)


def child(root: Path, name: str) -> Path:
    if not isinstance(name, str) or not name or name.startswith(".") or Path(name).name != name:
        raise ProjectError(f"Invalid workspace directory name {name!r}")
    path = root / name
    if path.resolve() != path:
        raise ProjectError(f"Unexpected link at {path}")
    return path


@contextmanager
def exclusive(root: Path) -> Iterator[None]:
    if (root / ".yae").is_symlink() or (root / "deps").is_symlink():
        raise ProjectError(f"Workspace directories cannot be links in {root}")
    (root / ".yae").mkdir(exist_ok=True)
    with (root / ".yae/lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@dataclass
class Workspace:
    root: Path
    config: dict

    @classmethod
    def find(cls, path: Path) -> Workspace | None:
        path = path.resolve()
        for root in (path, *path.parents):
            if (root / MARKER).is_file():
                config = read(root / MARKER)
                if config.get("version") != 1 or not isinstance(config.get("overrides", {}), dict):
                    raise ProjectError(f"Invalid workspace configuration in {root / MARKER}")
                return cls(root, config)
        return None

    @property
    def projects(self) -> list[Path]:
        names = self.config.get("projects")
        if not isinstance(names, list):
            raise ProjectError(f"Missing projects in {self.root / MARKER}")
        projects = [child(self.root, name) for name in names]
        if len(set(projects)) != len(names) or {"deps", "state", "projects"}.intersection(names):
            raise ProjectError("Invalid or duplicate workspace projects")
        return projects

    @property
    def active(self) -> Path:
        for project in self.projects:
            if self.config.get("active_project") == project.name:
                return project
        raise ProjectError(f"Set active_project in {self.root / MARKER} or run yae workspace use NAME")

    @property
    def state(self) -> Path:
        return self.root / ".yae/state.json"

    def checkouts(self) -> dict:
        return read(self.state) if self.state.exists() else {}

    def save(self) -> None:
        write(self.root / MARKER, self.config)
        import hashlib
        key = hashlib.sha256(os.fsencode(self.root)).hexdigest()
        write(data_dir() / ".yae/workspaces" / (key + ".json"), {"root": str(self.root)})


def registered() -> Iterator[Workspace]:
    for entry in sorted((data_dir() / ".yae/workspaces").glob("*.json")):
        root = Path(read(entry)["root"])
        if (root / MARKER).is_file():
            yield Workspace(root, read(root / MARKER))


def publish_database(project_dir: Path, build_dir: Path) -> None:
    root = project_dir.parent
    link = root / "compile_commands.json"
    database = build_dir / link.name
    owner = root / ".yae/database"
    if link.is_symlink() and (not owner.is_file() or read(owner).get("link") != str(link.readlink())):
        raise ProjectError(f"Refusing to replace an unmanaged symlink at {link}")
    if link.exists() and not link.is_symlink():
        raise ProjectError(f"Refusing to overwrite {link}")
    if not database.is_file():
        if link.is_symlink():
            link.unlink()
        return
    with tempfile.TemporaryDirectory(dir=root) as temp:
        staged = Path(temp) / link.name
        staged.symlink_to(os.path.relpath(database, root))
        write(owner, {"link": str(staged.readlink())})
        staged.replace(link)
