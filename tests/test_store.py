from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess

import pytest

from yae.errors import YaeError
from yae.store import RepositoryStore


def git(path: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", path, "-c", "user.name=Fixture", "-c", "user.email=test@example.org",
         "-c", "commit.gpgsign=false", *args], text=True
    ).strip()


def commit(path: Path, text: str) -> str:
    (path / "file").write_text(text)
    git(path, "add", ".")
    git(path, "commit", "-qm", text)
    return git(path, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "local repo"
    path.mkdir()
    git(path, "init", "-qb", "main")
    (path / ".gitignore").write_text("*.secret\n")
    commit(path, "initial")
    return path


def test_resolve_refresh_and_offline(tmp_path: Path, repo: Path):
    data = tmp_path / "data"
    store = RepositoryStore(data)
    url = str(repo)
    first = store.resolve(url, "main")
    git(repo, "tag", "-am", "tag", "v1")
    second = commit(repo, "second")
    assert first != second
    assert store.resolve(url, "main") == first
    assert store.resolve(url, "main", refresh=True) == second
    assert store.resolve(url, "HEAD") == second
    assert store.resolve(url, "v1") == first
    repo.rename(tmp_path / "away")
    offline = RepositoryStore(data, offline=True)
    assert offline.resolve(url, first) == first
    assert offline.resolve(url, "main") == second
    with pytest.raises(YaeError):
        offline.resolve(url, "missing")
    with pytest.raises(YaeError):
        offline.resolve(url, "main", refresh=True)
    with pytest.raises(YaeError):
        store.resolve(url, "main", refresh=True)
    assert offline.resolve(url, "main") == second


def test_worktree_lifecycle(tmp_path: Path, repo: Path):
    store = RepositoryStore(tmp_path / "data")
    url = str(repo)
    first = git(repo, "rev-parse", "HEAD")
    second = commit(repo, "second")
    dest = tmp_path / "a" / "checkout"
    store.add(url, first, dest)
    assert store.verify(url, dest) == first
    assert git(dest, "branch", "--show-current") == ""
    with pytest.raises(YaeError):
        store.add(url, first, dest)
    with pytest.raises(YaeError):
        store.move(url, "main", dest, first)
    store.move(url, second, dest, first)
    assert store.verify(url, dest) == second
    assert (dest / "file").read_text() == "second"
    store.remove(url, dest, second, dry_run=True)
    assert dest.exists()
    store.remove(url, dest, second)
    assert not dest.exists()
    assert git(repo, "branch", "--show-current") == "main"


@pytest.mark.parametrize("kind", ["tracked", "untracked", "ignored", "branch", "wrong_head", "hidden"])
def test_never_discard_local_work(tmp_path: Path, repo: Path, kind: str):
    url = str(repo)
    store = RepositoryStore(tmp_path / "data")
    dest = tmp_path / "checkout"
    first = store.resolve(url, "main")
    second = commit(repo, "second")
    store.add(url, first, dest)
    if kind == "branch":
        git(dest, "switch", "-c", "local")
    elif kind == "hidden":
        git(dest, "update-index", "--assume-unchanged", "file")
        (dest / "file").write_text("local")
    elif kind == "wrong_head":
        commit(dest, "unpublished")
    else:
        name = {"tracked": "file", "untracked": "new", "ignored": "keys.secret"}[kind]
        (dest / name).write_text("valuable")
    before = git(dest, "rev-parse", "HEAD")
    with pytest.raises(YaeError):
        store.move(url, second, dest, first)
    with pytest.raises(YaeError):
        store.remove(url, dest, first, dry_run=True)
    with pytest.raises(YaeError):
        store.remove(url, dest, first)
    assert git(dest, "rev-parse", "HEAD") == before


def test_ownership(tmp_path: Path, repo: Path):
    store = RepositoryStore(tmp_path / "data")
    url = str(repo)
    other = tmp_path / "other"
    git(tmp_path, "clone", url, str(other))
    dest = tmp_path / "checkout"
    sha = store.resolve(str(other), "main")
    store.add(url, sha, dest)
    alias = tmp_path / "alias"
    alias.symlink_to(dest)
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / ".git").write_bytes((dest / ".git").read_bytes())
    for origin, path in [(str(other), dest), (url, repo), (url, alias), (url, fake)]:
        with pytest.raises(YaeError):
            store.verify(origin, path)
    assert store.verify(url, dest) == sha


def test_offline_resolution_ignores_standalone_clones(tmp_path: Path, repo: Path):
    data = tmp_path / "data"
    legacy = data / "Example" / "Demo" / "main"
    git(tmp_path, "clone", str(repo), str(legacy))
    git(legacy, "remote", "set-url", "origin", "git@github.com:Example/Demo.git")
    commit(legacy, "local")
    store = RepositoryStore(data, offline=True)
    with pytest.raises(YaeError, match="offline"):
        store.resolve("https://github.com/Example/Demo", "main")
    url, sha = store.import_checkout(legacy)
    assert store.resolve("https://github.com/example/demo", sha) == git(legacy, "rev-parse", "HEAD")
    assert store.resolve(url, sha) == sha


def test_shared_store(tmp_path: Path, repo: Path):
    store = RepositoryStore(tmp_path / "data")
    first = git(repo, "rev-parse", "HEAD")
    git(repo, "branch", "old")
    second = commit(repo, "second")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda ref: store.resolve(str(repo), ref), ["old", "main"] * 3))
    assert results == [first, second] * 3


@pytest.mark.parametrize("ref", ["--all", "main:refs/heads/write", "main~1", "../foo", ""])
def test_invalid_refs(tmp_path: Path, repo: Path, ref: str):
    with pytest.raises(YaeError):
        RepositoryStore(tmp_path / "data").resolve(str(repo), ref)


def test_import_shallow_local_head_offline(tmp_path: Path, repo: Path):
    store = RepositoryStore(tmp_path / "data", offline=True)
    commit(repo, "second")
    source = tmp_path / "shallow"
    git(tmp_path, "clone", "--depth=1", repo.as_uri(), str(source))
    url = "https://github.com/Example/Game"
    git(source, "remote", "set-url", "origin", url)
    sha = commit(source, "unpublished")
    (source / "file").write_text("working changes")
    assert store.import_checkout(source) == (url, sha)
    dest = tmp_path / "copy"
    store.add(url, sha, dest)
    assert (dest / "file").read_text() == "unpublished"
    assert (source / "file").read_text() == "working changes"
    with pytest.raises(YaeError, match="offline"):
        store.resolve(url, "main")


def test_offline_local_source(tmp_path: Path, repo: Path):
    store = RepositoryStore(tmp_path / "data", offline=True)
    sha = git(repo, "rev-parse", "HEAD")
    assert store.resolve(str(repo), "main") == sha
    assert store.import_checkout(repo) == (str(repo), sha)


def test_import_local_file_uri(tmp_path: Path, repo: Path):
    store = RepositoryStore(tmp_path / "data", offline=True)
    source = tmp_path / "shallow"
    git(tmp_path, "clone", "--depth=1", repo.as_uri(), str(source))
    sha = commit(source, "local")
    assert store.import_checkout(source) == (repo.as_uri(), sha)
    store.add(str(repo), sha, tmp_path / "copy")
