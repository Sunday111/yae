"""Shared Git object storage and guarded workspace worktrees."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote, urlsplit
from tempfile import TemporaryDirectory

from yae.errors import YaeError
from yae.git import normalize_url
from yae.github_link import parse_repo_path_from_url, versioned_repo_path


_SHA = re.compile(r"[0-9a-fA-F]{40}")


def repository_key(url: str) -> str:
    if url.startswith("file:///"):
        url = unquote(urlsplit(url).path)
    if Path(url).is_absolute():
        return str(Path(url).resolve())
    name = parse_repo_path_from_url(normalize_url(url.rstrip("/")))
    if not name or not re.fullmatch(r"[\w-]+/[\w.-]+", name) or name.split("/")[1] in {".", ".."}:
        raise YaeError(f"Expected a GitHub URL or absolute repository path, got {url!r}")
    return f"https://github.com/{name.lower()}"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _git(path: Path, *args: str, optional: bool = False) -> str:
    env = os.environ.copy()
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE"):
        env.pop(name, None)
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1")
    result = subprocess.run(
        ["git", "-C", path, *args], env=env, capture_output=True, errors="surrogateescape",
    )
    if result.returncode:
        if optional:
            return ""
        raise YaeError(f"git {args[0]} failed in {path}: {result.stderr.strip() or result.returncode}")
    return result.stdout.rstrip("\n")


class RepositoryStore:
    def __init__(self, data: Path, offline: bool = False):
        self.data = data.resolve()
        self.offline = offline

    @contextmanager
    def _locked(self, url: str, *, create: bool = False) -> Iterator[Path]:
        key = repository_key(url)
        root = self.data / "repositories"
        bare = root / f"{_digest(key)}.git"
        try:
            if root.parent.is_symlink() or root.is_symlink():
                raise YaeError(f"Unexpected symlink in repository store {root}")
            root.mkdir(parents=True, exist_ok=True)
            with bare.with_suffix(".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if not bare.exists() and create:
                    with TemporaryDirectory(dir=root) as tmp:
                        _git(Path(tmp), "init", "--bare", "--quiet")
                        _git(Path(tmp), "remote", "add", "origin", url)
                        Path(tmp).rename(bare)
                if bare.is_symlink() or not bare.is_dir() or _git(bare, "rev-parse", "--is-bare-repository") != "true":
                    raise YaeError(f"Missing or invalid repository store for {url}")
                if repository_key(_git(bare, "config", "--local", "--get", "remote.origin.url")) != key:
                    raise YaeError(f"Unexpected origin in {bare}")
                yield bare
        except OSError as error:
            raise YaeError(f"Cannot access repository for {url}: {error}") from error

    def import_checkout(self, source: Path) -> tuple[str, str]:
        """Snapshot the local HEAD, including unpublished commits, without changing it."""
        source = source.resolve()
        if not source.is_dir() or not (source / ".git").exists():
            raise YaeError(f"Expected a Git checkout at {source}")
        url = _git(source, "config", "--local", "--get", "remote.origin.url", optional=True) or str(source)
        with self._locked(url, create=True) as bare:
            sha = _git(source, "rev-parse", "--verify", "HEAD^{commit}")
            _git(bare, "fetch", "--update-shallow", "--no-tags", "--no-recurse-submodules", str(source), sha)
            _git(bare, "update-ref", f"refs/yae/commits/{sha}", sha)
            return url, sha

    def _seed(self, bare: Path, url: str, ref: str) -> bool:
        """Import a legacy clone's remote-tracking ref, never its local branch."""
        name = parse_repo_path_from_url(normalize_url(url.rstrip("/")))
        if not name:
            return False
        source = self.data / versioned_repo_path(name, ref)
        if not (source / ".git").exists() or not source.resolve().is_relative_to(self.data):
            return False
        origin = _git(source, "config", "--local", "--get", "remote.origin.url", optional=True)
        if not origin or repository_key(origin) != repository_key(url):
            return False
        candidates = [ref] if _SHA.fullmatch(ref) else [f"refs/remotes/origin/{ref}", f"refs/tags/{ref}"]
        for candidate in candidates:
            if _git(source, "rev-parse", "--verify", "--quiet", candidate + "^{commit}", optional=True):
                _git(bare, "fetch", "--update-shallow", "--no-tags", "--no-recurse-submodules", str(source), candidate)
                return True
        return False

    def _resolve(self, bare: Path, url: str, ref: str, refresh: bool = False) -> str:
        pinned = _SHA.fullmatch(ref)
        cache = f"refs/yae/resolved/{_digest(ref)}"
        if pinned or not refresh:
            rev = ref if pinned else cache
            commit = _git(bare, "rev-parse", "--verify", "--quiet", rev + "^{commit}", optional=True)
            if commit:
                if pinned and commit != ref.lower():
                    raise YaeError(f"Expected a commit SHA, got {ref}")
                return commit
        if refresh or not self._seed(bare, url, ref):
            if self.offline and not Path(repository_key(url)).is_absolute():
                raise YaeError(f"Cannot fetch {url} {ref} offline")
            _git(bare, "fetch", "--update-shallow", "--no-tags", "--no-recurse-submodules", "origin", ref)
        commit = _git(bare, "rev-parse", "--verify", "FETCH_HEAD^{commit}")
        if pinned and commit != ref.lower():
            raise YaeError(f"Expected commit {ref} from {url}, got {commit}")
        # Keep old locks reachable even after a branch is force-pushed and Git runs GC.
        _git(bare, "update-ref", f"refs/yae/commits/{commit}", commit)
        if not pinned:
            _git(bare, "update-ref", cache, commit)
        return commit

    def resolve(self, url: str, ref: str, *, refresh: bool = False) -> str:
        if not ref or ref.startswith("-") or "\x00" in ref:
            raise YaeError(f"Invalid Git ref {ref!r}")
        with self._locked(url, create=True) as bare:
            _git(bare, "check-ref-format", "refs/heads/" + ref)
            return self._resolve(bare, url, ref, refresh)

    def add(self, url: str, commit: str, destination: Path) -> None:
        if not _SHA.fullmatch(commit):
            raise YaeError(f"Expected a full commit SHA, got {commit!r}")
        with self._locked(url, create=True) as bare:
            if destination.exists() or destination.is_symlink():
                raise YaeError(f"Destination already exists: {destination}")
            sha = self._resolve(bare, url, commit)
            _git(bare, "worktree", "add", "--detach", str(destination.absolute()), sha)

    @staticmethod
    def _verify(bare: Path, destination: Path) -> str:
        marker = destination / ".git"
        if destination.is_symlink() or marker.is_symlink() or not marker.is_file():
            raise YaeError(f"Expected a managed worktree at {destination}")
        git_dir = Path(_git(destination, "rev-parse", "--absolute-git-dir")).resolve()
        if (git_dir.parent != bare / "worktrees"
                or Path((git_dir / "gitdir").read_text().rstrip("\n")) != marker.resolve()
                or Path(_git(destination, "rev-parse", "--show-toplevel")) != destination.resolve()
                or Path(_git(destination, "rev-parse", "--path-format=absolute", "--git-common-dir")) != bare):
            raise YaeError(f"Worktree at {destination} does not belong to {bare}")
        return _git(destination, "rev-parse", "--verify", "HEAD^{commit}")

    def verify(self, url: str, destination: Path) -> str:
        with self._locked(url) as bare:
            return self._verify(bare, destination)

    def check_locked(self, url: str, destination: Path, commit: str) -> None:
        with self._locked(url) as bare:
            self._check_clean(bare, destination, commit, removing=False)

    def _check_clean(self, bare: Path, destination: Path, previous: str, *, removing: bool = True) -> None:
        if self._verify(bare, destination) != previous:
            raise YaeError(f"Worktree {destination} no longer matches locked commit {previous}")
        if removing and _git(destination, "symbolic-ref", "--quiet", "HEAD", optional=True):
            raise YaeError(f"Expected detached HEAD at {destination}")
        # Git status omits local edits hidden by assume-unchanged or skip-worktree.
        entries = _git(destination, "ls-files", "-v", "-z").split("\0")
        if any(entry and (entry[0].islower() or entry[0] == "S") for entry in entries):
            raise YaeError(f"Worktree {destination} has hidden index entries")
        if _git(destination, "status", "--porcelain=v1", "--untracked-files=all",
                * (["--ignored=matching"] if removing else []), "--ignore-submodules=none", "-z"):
            raise YaeError(f"Worktree {destination} has changes, untracked or ignored files")

    def move(self, url: str, commit: str, destination: Path, previous: str) -> None:
        if not _SHA.fullmatch(commit):
            raise YaeError(f"Expected a full commit SHA, got {commit!r}")
        with self._locked(url) as bare:
            self._check_clean(bare, destination, previous)
            sha = self._resolve(bare, url, commit)
            _git(destination, "checkout", "--detach", "--no-overwrite-ignore", sha)

    def remove(self, url: str, destination: Path, previous: str, *, dry_run: bool = False) -> None:
        with self._locked(url) as bare:
            self._check_clean(bare, destination, previous)
            if not dry_run:
                _git(bare, "worktree", "remove", str(destination.absolute()))
