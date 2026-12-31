from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
import re
import tempfile

from yae.errors import ProjectError
from yae.git import normalize_url
from yae.module import ModuleType
from yae.repository_fetcher import RepositoryFetcher
from yae.resolver import resolve_project, ResolvedProject
from yae.store import RepositoryStore, repository_key
from yae.workspace import read, write

LOCK = "yae.lock.json"


def pins(project: Path) -> dict:
    path = project / LOCK
    if not path.is_file():
        raise ProjectError(f"Missing {path}. Run yae lock in the workspace.")
    lock = read(path)
    repos = lock.get("repositories")
    if lock.get("version") != 1 or not isinstance(repos, dict):
        raise ProjectError(f"Invalid lockfile {path}")
    for key, item in repos.items():
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("url", "ref", "commit")) or not re.fullmatch("[0-9a-f]{40}", item["commit"]):
            raise ProjectError(f"Invalid locked dependency {key} in {path}")
    return repos


def repository_name(url: str) -> str:
    return normalize_url(url).removeprefix("https://github.com/")


class LockBuilder(RepositoryFetcher):
    """Read dependency manifests from pristine commits, independent of local edits."""

    def __init__(self, store: RepositoryStore, previous: dict, update: str | None, precise: str | None,
                 cleanup: ExitStack, root: Path):
        super().__init__()
        self.store = store
        self.previous = previous
        self.update = update
        self.precise = precise
        self.cleanup = cleanup
        self.root = root
        self.result: dict[str, dict[str, str]] = {}
        self.updated: set[str] = set()

    def ensure(self, path: Path, git_url: str, git_tag: str) -> bool:
        key = path.as_posix()
        if key in self.result:
            if self.result[key]["url"] != git_url or self.result[key]["ref"] != git_tag:
                raise ProjectError(f"Conflicting dependencies at {key}")
            return True
        name = repository_name(git_url)
        old = self.previous.get(key, {})
        if self.update in ("*", name, Path(name).name):
            self.updated.add(name)
            commit = self.store.resolve(git_url, self.precise or git_tag, refresh=True)
        elif old.get("url") == git_url and old.get("ref") == git_tag:
            commit = old["commit"]
        else:
            commit = self.store.resolve(git_url, git_tag)
        if any(repository_key(row["url"]) == repository_key(git_url) and row["commit"] != commit for row in self.result.values()):
            raise ProjectError(f"Conflicting revisions of {git_url}")
        self.result[key] = {"url": git_url, "ref": git_tag, "commit": commit}
        folder = self.root / str(len(self.result))
        self.store.add(git_url, commit, folder)
        self.cleanup.callback(self.store.remove, git_url, folder, commit)
        self.paths[path] = folder
        return True


def make_lock(project: Path, store: RepositoryStore, update: str | None = None,
              precise: str | None = None, dry_run: bool = False) -> None:
    file = project / LOCK
    previous = pins(project) if file.exists() else {}
    with tempfile.TemporaryDirectory(prefix="yae-lock-") as directory, ExitStack() as cleanup:
        builder = LockBuilder(store, previous, update, precise, cleanup, Path(directory))
        resolved = resolve_project(project, provider=builder)
        if update and update != "*" and len(builder.updated) != 1:
            raise ProjectError(f"Unknown or ambiguous repository {update!r}, use owner/repository")
        artifacts = artifact_pins(resolved)
    for key in sorted(previous.keys() | builder.result.keys()):
        old = previous.get(key, {}).get("commit")
        new = builder.result.get(key, {}).get("commit")
        if old != new:
            print(f"{key}  {old or '-'} -> {new or '-'}")
    if not dry_run:
        write(file, {"version": 1, "repositories": builder.result, "artifacts": artifacts})


def artifact_pins(result: ResolvedProject) -> dict:
    return {module.name: {key: value.sha256 for key, value in module.artifacts.items()}
            for module in result.binaries()}
