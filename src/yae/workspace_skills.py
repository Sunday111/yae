from pathlib import Path

from yae.workspace import Workspace, child, read, write


GUIDANCE = """# Workspace skills

Each YAE link at `.agents/skills/<project>` points into a member worktree.
Resolve the real path of the selected `SKILL.md` before following relative
links. Read the owning project's `AGENTS.md` if present. Unless the skill
says otherwise, run its setup and commands from that project's root, in
the same shell. For example, use `cd <project>` from the workspace root.
"""


def _target(name: str) -> Path:
    return Path("../..") / name / ".agents/skills"


def _sync_guide(guide: Path, needed: bool, generated: bool) -> bool:
    if guide.is_symlink():
        return False
    if guide.exists():
        if not generated or not guide.is_file() or guide.read_bytes() != GUIDANCE.encode():
            return False
        if not needed:
            guide.unlink()
    elif needed:
        with guide.open("x") as file:
            file.write(GUIDANCE)
    return needed


def sync_skills(ws: Workspace, *, remove: bool = False) -> None:
    state = ws.root / ".yae/skills.json"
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

    generated = _sync_guide(ws.root / "AGENTS.md", bool(owned), previous.get("guide", False))
    write(state, {"links": sorted(owned), "guide": generated})
