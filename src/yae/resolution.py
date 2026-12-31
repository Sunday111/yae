from pathlib import Path
import hashlib

from yae.binary_artifact_fetcher import BinaryArtifactFetcher
from yae.errors import ProjectError
from yae.lockfile import LOCK, pins, repository_name, artifact_pins
from yae.repository_fetcher import RepositoryFetcher
from yae.resolver import ResolvedProject, resolve_project
from yae.settings import data_dir
from yae.store import RepositoryStore, repository_key
from yae.workspace import Workspace, child, exclusive, read, write


class Bindings(RepositoryFetcher):
    def __init__(self, ws: Workspace, project: Path, store: RepositoryStore, locked: bool, sync: bool):
        super().__init__()
        self.ws = ws
        self.store = store
        self.locked = locked
        self.sync = sync
        self.binary_fetcher = BinaryArtifactFetcher(data_dir() / "artifacts", store.offline)
        self.state = ws.checkouts()
        self.urls = {repository_key(url): url for url in self.state}
        self.overrides = {name.casefold(): value for name, value in ws.config.get("overrides", {}).items()}
        if locked and self.overrides:
            raise ProjectError("Workspace overrides are forbidden in locked builds")
        self.expected = pins(project)
        self.choices: dict[str, dict[str, str]] = {}
        for member in ws.projects:
            if (member / LOCK).exists():
                for item in pins(member).values():
                    url = repository_key(item["url"])
                    choices = self.choices.setdefault(url, {})
                    if member.name in choices and choices[member.name] != item["commit"]:
                        raise ProjectError(f"Multiple revisions of {url} in {member}")
                    choices[member.name] = item["commit"]
        self.bound: dict[str, Path] = {}

    def select(self, url: str, commit: str, existing: dict) -> tuple[str, str | None]:
        name = repository_name(url)
        choices = self.choices.get(repository_key(url), {})
        override = self.overrides.get(name.casefold())
        if override is None:
            if len(set(choices.values())) > 1:
                raise ProjectError(f"Conflicting pins for {name}: {choices}. Set overrides.{name} in yae_workspace.json")
            return commit, None
        if isinstance(override, dict):
            if set(override) == {"from_project"} and override["from_project"] in choices:
                return choices[override["from_project"]], None
            ref = override.get("ref")
            if set(override) == {"ref"} and isinstance(ref, str):
                if not self.sync and existing.get("override") == ref:
                    return existing["commit"], ref
                return self.store.resolve(url, ref, refresh=self.sync and not self.store.offline), ref
        raise ProjectError(f"Invalid override for {name}")

    def ensure(self, path: Path, git_url: str, git_tag: str) -> bool:
        item = self.expected.get(path.as_posix(), {})
        if item.get("url") != git_url or item.get("ref") != git_tag:
            raise ProjectError(f"Dependency {path} differs from the lock. Run yae lock.")
        key = repository_key(git_url)
        if key not in self.bound:
            self.bound[key] = self.checkout(self.urls.get(key, git_url), item["commit"])
        self.paths[path] = self.bound[key]
        return True

    def checkout(self, url: str, pin: str) -> Path:
        ws = self.ws
        name = repository_name(url)
        record = self.state.get(url, {})
        commit, ref = self.select(url, pin, record)
        folder = record.get("folder", Path(name).name)
        taken = {item["folder"] for item in self.state.values()}
        if not record and folder in taken:
            folder = name.replace("/", "_")
            if folder in taken:
                folder += "_" + hashlib.sha256(url.encode()).hexdigest()[:12]
        dest = child(ws.root / "deps", folder)
        if not record:
            self.store.add(url, commit, dest)
        else:
            head = self.store.verify(url, dest)
            if commit != record["commit"]:
                if not self.sync:
                    raise ProjectError(f"Revision changed for {name}. Run yae workspace sync")
                self.store.move(url, commit, dest, record["commit"])
            elif self.locked and head != commit:
                raise ProjectError(f"HEAD differs from the lock in {dest}")
        if self.locked:
            self.store.check_locked(url, dest, commit)
        self.state[url] = {"folder": folder, "commit": commit, "override": ref}
        if record != self.state[url]:
            write(ws.state, self.state)
        return dest


def resolve_member(project_dir: Path, *, locked: bool, offline: bool, sync: bool = False) -> ResolvedProject:
    ws = Workspace.find(project_dir)
    if not ws or project_dir not in ws.projects:
        raise ProjectError(f"No workspace member at {project_dir}")
    with exclusive(ws.root):
        provider = Bindings(ws, project_dir, RepositoryStore(data_dir(), offline), locked, sync)
        result = resolve_project(project_dir, provider=provider)
        if set(provider.expected) != {str(key) for key in provider.paths}:
            raise ProjectError(f"Stale lock for {project_dir.name}. Run yae lock.")
        if artifact_pins(result) != read(project_dir / LOCK).get("artifacts", {}):
            raise ProjectError("Binary artifact pins changed. Run yae lock.")
        for module in result.binaries():
            provider.binary_fetcher.ensure(module)
        write(ws.root / ".yae" / (project_dir.name + ".json"),
              {str(k): str(v.relative_to(ws.root)) for k, v in provider.paths.items()})
        return result
