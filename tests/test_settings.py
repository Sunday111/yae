from pathlib import Path

from yae.settings import data_dir


def test_repository_store_is_separate_from_workspace(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("YAE_DATA_DIR", str(tmp_path / "store"))
    assert data_dir() == tmp_path / "store"
    assert data_dir() != tmp_path / "project" / "deps"


def test_default_store(monkeypatch) -> None:
    monkeypatch.delenv("YAE_DATA_DIR", raising=False)
    assert data_dir() == Path.home() / "yae_data"
