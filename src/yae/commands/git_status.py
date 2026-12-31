from __future__ import annotations

from pathlib import Path
import argparse

from rich.console import Console
from rich.markup import escape

from yae import git
from yae.commands.base import Command
from yae.commands.base import CommandContext


class GitStatusCommand(Command):
    name = "git-status"
    help = "Show git status for workspace projects and dependencies"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--all", action="store_true", help="Also list clean repositories and non-git paths")

    def run(self, context: CommandContext, args: argparse.Namespace) -> None:
        workspace = context.workspace()
        repos = list(workspace.projects)
        deps = workspace.root / "deps"
        if not deps.is_symlink() and deps.is_dir():
            repos.extend(path for path in sorted(deps.iterdir()) if not path.is_symlink() and path.is_dir())

        console = Console()
        shown = 0
        for repo in repos:
            label = escape(repo.relative_to(workspace.root).as_posix())
            marker = repo / ".git"
            lines = git.status_short(repo) if marker.exists() and not marker.is_symlink() else None
            if lines is None:
                if args.all:
                    console.print(f"[yellow]{label}[/] [red](not a git repository)[/]")
                    shown += 1
                continue

            push_note = self._push_note(repo)
            if not lines and push_note is None:
                if args.all:
                    console.print(f"[green]{label}[/] clean")
                    shown += 1
                continue

            parts = [f"[bold yellow]{label}[/]"]
            if lines:
                noun = "change" if len(lines) == 1 else "changes"
                parts.append(f"[dim]({len(lines)} {noun})[/]")
            if push_note is not None:
                parts.append(f"[cyan]({push_note})[/]")
            console.print(" ".join(parts))
            for line in lines:
                console.print(f"  {line}", markup=False)
            shown += 1

        if shown == 0:
            console.print("No repositories with changes.")

    @staticmethod
    def _push_note(repo: Path) -> str | None:
        """A note about commits the remote does not have, or None when there is nothing to tell.

        Detached checkouts (dependencies pinned to tags) are not reported."""
        unpushed = git.unpushed_commit_count(repo)
        if unpushed is None:
            # A branch that never got an upstream is entirely unpushed; repositories
            # without remotes have nowhere to push to, so stay silent about them.
            if git.current_branch(repo) is not None and git.has_remotes(repo):
                return "branch has no upstream"
            return None
        if unpushed == 0:
            return None
        noun = "commit" if unpushed == 1 else "commits"
        return f"{unpushed} {noun} not pushed"
