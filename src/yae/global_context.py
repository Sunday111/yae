from pathlib import Path

from yae.project_config import ProjectConfig


class GlobalContext:
    def __init__(self, project_root: Path):
        self.root_dir = project_root.resolve()
        self.project_config = ProjectConfig(self.root_dir)
        self.checkout_paths: dict[Path, Path] = {}
