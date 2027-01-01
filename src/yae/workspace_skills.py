from pathlib import Path

from yae.errors import ProjectError
from yae.workspace import Workspace, child, read, write


def _target(name: str) -> Path:
    return Path("../..") / name / ".agents/skills"


def sync_skills(ws: Workspace, *, remove: bool = False) -> None:
    state = ws.root / ".yae/skill-links"
    if state.is_symlink():
        raise ProjectError(f"Unexpected symlink at {state}")
    previous = read(state) if state.exists() else {}
    projects = [] if remove else [
        p for p in ws.projects if (p / ".agents/skills").is_dir()
        and (p / ".agents/skills").resolve().is_relative_to(p)
    ]
    if not projects and not previous:
        return

    directory = ws.root / ".agents/skills"
    if directory.parent.is_symlink() or directory.is_symlink() or any(
        p.exists() and not p.is_dir() for p in (directory.parent, directory)
    ):
        print(f"Skipping workspace skills. Expected a local directory at {directory}.")
        return

    owned = set()
    for name in previous.get("links", []):
        project = child(ws.root, name)
        link = directory / name
        if link.is_symlink() and link.readlink() == _target(name):
            if project in projects:
                owned.add(name)
            else:
                link.unlink()

    for project in projects:
        if project.name in owned:
            continue
        directory.mkdir(parents=True, exist_ok=True)
        link = directory / project.name
        try:
            link.symlink_to(_target(project.name))
        except FileExistsError:
            print(f"Keeping existing {link}.")
        else:
            owned.add(project.name)

    write(state, {"links": sorted(owned)})
