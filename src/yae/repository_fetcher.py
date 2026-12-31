from pathlib import Path

from yae.errors import FetchError


class RepositoryFetcher:
    """Bind logical manifest paths to physical checkout roots during resolution."""

    def __init__(self) -> None:
        self.paths: dict[Path, Path] = {}

    def ensure(self, path: Path, git_url: str, git_tag: str) -> bool:
        if path not in self.paths:
            raise FetchError(f"No workspace binding for {path}. Run yae workspace sync.")
        return True
