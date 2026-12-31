from __future__ import annotations

import argparse
import json
from pathlib import Path

from yae import git
from yae.commands.base import Command, CommandContext, add_project_dir_argument, add_resolution_arguments
from yae.commands.common import get_build_dir
from yae.errors import ProjectError
from yae.lockfile import LOCK, make_lock, pins, repository_name
from yae.module import ModuleType
from yae.resolution import resolve_member
from yae.settings import data_dir
from yae.store import RepositoryStore, repository_key
from yae.workspace import MARKER, Workspace, child, exclusive, publish_database, read, registered, write


def _add(ws: Workspace, source: Path | str, store: RepositoryStore, ref: str = "main") -> Path:
    with exclusive(ws.root):
        if (ws.root / MARKER).is_file():
            ws.config = read(ws.root / MARKER)
        managed = ws.root / ".yae/projects.json"
        records = read(managed) if managed.exists() else {}
        if isinstance(source, Path):
            name = read(source / "yae_project.json").get("name")
            if source.parent == ws.root:
                name = source.name
                if (source / MARKER).exists():
                    raise ProjectError("Nested workspaces are not supported")
                url = commit = None
            else:
                url, commit = store.import_checkout(source)
                if git.status_short(source):
                    print(f"Using committed HEAD only. Local changes remain in {source}.")
        else:
            url = source
            name = Path(repository_name(url)).name
            commit = store.resolve(url, ref, refresh=not store.offline)
        if not isinstance(name, str):
            raise ProjectError("Missing project name")
        dest = child(ws.root, name)
        if name in ("deps", "state", "projects") or dest in ws.projects:
            raise ProjectError(f"Reserved or duplicate project name: {name}")
        if url and commit:
            store.add(url, commit, dest)
            if not (dest / "yae_project.json").is_file():
                store.remove(url, dest, commit)
                raise ProjectError(f"No yae_project.json at {url} {commit}")
            records[name] = {"url": url, "commit": commit}
            write(managed, records)
        if not ws.projects:
            ws.config["active_project"] = name
        ws.config["projects"].append(name)
        ws.save()
        return dest


def _sync(project: Path, context: CommandContext) -> None:
    if context.locked or (project / LOCK).exists():
        resolve_member(project, locked=context.locked, offline=context.offline, sync=True)
    else:
        print(f"No lockfile in {project}. Run yae lock before building.")


def _create(root: Path, source: Path | str, context: CommandContext, ref: str = "main") -> None:
    if Workspace.find(root) or (root / ".yae").exists() or (root / "deps").exists():
        raise ProjectError(f"Already a workspace or reserved directories exist at {root}")
    if root == data_dir() or data_dir().is_relative_to(root):
        raise ProjectError("Keep the repository store outside the workspace")
    if (root / "compile_commands.json").is_symlink() or (root / "compile_commands.json").exists():
        raise ProjectError("Destination already contains compile_commands.json")
    root.mkdir(parents=True, exist_ok=True)
    ws = Workspace(root, {"version": 1, "projects": [], "overrides": {}})
    project = _add(ws, source, RepositoryStore(data_dir(), context.offline), ref)
    print(f"Created {root}")
    _sync(project, context)


class Clone(Command):
    name = "clone"
    help = "Create an isolated workspace for a Git project"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("url")
        parser.add_argument("ref", nargs="?", default="main")
        parser.add_argument("--workspace_dir", type=Path)
        add_resolution_arguments(parser)

    def run(self, context: CommandContext, args: argparse.Namespace) -> None:
        root = args.workspace_dir or data_dir() / "workspaces" / Path(repository_name(args.url)).name
        _create(root.resolve(), args.url, context, args.ref)


def _status(ws: Workspace) -> dict:
    expected = {repository_key(item["url"]) for member in ws.projects if (member / LOCK).exists()
                for item in pins(member).values()}
    rows = []
    members = read(ws.root / ".yae/projects.json") if (ws.root / ".yae/projects.json").exists() else {}
    paths = [(project, members.get(project.name, {}), False) for project in ws.projects]
    for url, record in ws.checkouts().items():
        paths.append((child(ws.root / "deps", record["folder"]), record, repository_key(url) not in expected))
    for folder, record, obsolete in paths:
        rows.append(dict(path=str(folder.relative_to(ws.root)), head=git.run_git(folder, ["rev-parse", "HEAD"]) if folder.exists() else None,
                         branch=git.current_branch(folder) if folder.exists() else None, expected=record.get("commit"),
                         changes=git.status_short(folder) if folder.exists() else None, obsolete=obsolete))
    return dict(root=str(ws.root), active_project=ws.config.get("active_project"),
                overrides=ws.config.get("overrides", {}), checkouts=rows)


def _remove(root: Path, apply: bool) -> None:
    ws = Workspace.find(root)
    if not ws or ws.root != root:
        raise ProjectError(f"No workspace at {root}")
    with exclusive(root):
        store = RepositoryStore(data_dir(), True)
        state = ws.checkouts()
        managed = root / ".yae/projects.json"
        members = read(managed) if managed.exists() else {}
        items = [(url, child(root / "deps", rec["folder"]), rec["commit"]) for url, rec in state.items()]
        items.extend((rec["url"], child(root, name), rec["commit"]) for name, rec in members.items())
        for url, path, commit in items:
            print(f"Managed worktree {path}")
            store.remove(url, path, commit, dry_run=True)
        if not apply:
            print("Preview only. Pass --apply to remove these worktrees.")
            return
        for url, path, commit in items:
            store.remove(url, path, commit)
            if path.parent == root:
                del members[path.name]
                write(managed, members)
            else:
                del state[url]
                write(ws.state, state)
        link = root / "compile_commands.json"
        if link.is_symlink() and (root / ".yae/database").is_file() and str(link.readlink()) == read(root / ".yae/database").get("link"):
            link.unlink()
        (root / MARKER).rename(root / ".yae/removed.json")
        print("Managed worktrees removed. Local projects and workspace records retained.")


class WorkspaceCommand(Command):
    name = "workspace"
    help = "Manage isolated workspaces"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        sub = parser.add_subparsers(dest="action", required=True)
        create = sub.add_parser("create")
        create.add_argument("directory", type=Path)
        create.add_argument("--project_dir", type=Path, default=Path.cwd())
        add_resolution_arguments(create)
        add = sub.add_parser("add")
        add.add_argument("source", type=Path)
        add_resolution_arguments(add)
        sub.add_parser("use").add_argument("member")
        sub.add_parser("list")
        sub.add_parser("status").add_argument("--json", action="store_true")
        add_resolution_arguments(sub.add_parser("sync"))
        remove = sub.add_parser("remove")
        remove.add_argument("directory", type=Path)
        remove.add_argument("--apply", action="store_true")

    def run(self, context: CommandContext, args: argparse.Namespace) -> None:
        if args.action == "create":
            return _create(args.directory.resolve(), args.project_dir.resolve(), context)
        if args.action == "list":
            for item in registered():
                print(item.root, item.config.get("active_project", "-"))
            return
        if args.action == "remove":
            return _remove(args.directory.resolve(), args.apply)
        ws = context.workspace()
        if args.action == "add":
            _sync(_add(ws, args.source.resolve(), RepositoryStore(data_dir(), context.offline)), context)
        elif args.action == "use":
            with exclusive(ws.root):
                ws.config = read(ws.root / MARKER)
                ws.config["active_project"] = args.member
                publish_database(ws.active, get_build_dir(ws.active, None))
                ws.save()
        elif args.action == "sync":
            for project in ws.projects:
                _sync(project, context)
        elif args.action == "status":
            status = _status(ws)
            if args.json:
                print(json.dumps(status))
            else:
                print(f"{ws.root}  active {status['active_project']}  overrides {status['overrides']}")
                for row in status["checkouts"]:
                    flags = []
                    if row["obsolete"]:
                        flags.append("obsolete")
                    if row["expected"] and row["expected"] != row["head"]:
                        flags.append(f"expected {row['expected']}")
                    print(row["path"], row["head"] or "missing or unmanaged", row["branch"] or "detached",
                          *flags, *(row["changes"] or []))


class Lock(Command):
    name = "lock"
    help = "Reconcile the project's committed dependency pins"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        add_project_dir_argument(parser)
        parser.add_argument("--offline", action="store_true")
        parser.add_argument("--dry-run", action="store_true")

    def run(self, context: CommandContext, args: argparse.Namespace) -> None:
        project = context.project_dir()
        update = None
        if args.command == "update":
            if bool(args.repo) == args.all or (args.precise and args.all):
                raise ProjectError("Choose a repository [--precise REF] or --all")
            update = args.repo or "*"
        with exclusive(project.parent):
            make_lock(project, RepositoryStore(data_dir(), context.offline), update,
                      getattr(args, "precise", None), args.dry_run)


class Update(Lock):
    name = "update"
    help = "Refresh selected pins without changing unrelated revisions"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        super().add_arguments(parser)
        parser.add_argument("repo", nargs="?")
        parser.add_argument("--all", action="store_true")
        parser.add_argument("--precise")


class Metadata(Command):
    name = "metadata"
    help = "Print the resolved workspace graph as JSON"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        add_project_dir_argument(parser)
        add_resolution_arguments(parser)
        parser.add_argument("--format-version", type=int, choices=[1], default=1)

    def run(self, context: CommandContext, args: argparse.Namespace) -> None:
        project = context.project_dir()
        result = context.resolve_project(project)
        graph = result.module_registry
        modules = {}
        for key in sorted(graph.topological_sort()):
            module = graph.find(key)
            if module:
                path = (result.context.checkout_paths.get(module.local_path)
                        if module.module_type == ModuleType.GITCLONE else module.root_dir)
                modules[key] = dict(path=str(path) if path else None, dependencies=list(module.all_dependencies),
                                    kind=module.module_type.name, origin=result.module_origins[key].value)
        if args.command == "tree":
            if args.invert:
                if args.invert not in modules:
                    raise ProjectError(f"Unknown module {args.invert}")
                for key in modules:
                    modules[key]["parents"] = [k for k, item in modules.items() if key in item["dependencies"]]
            seen = set()

            def show(key: str, prefix: str) -> None:
                print(prefix + key + (" (*)" if key in seen else ""))
                if key not in seen:
                    seen.add(key)
                    for dep in modules[key]["parents" if args.invert else "dependencies"]:
                        show(dep, prefix + "  ")

            for key, entry in modules.items():
                if key == args.invert or (not args.invert and entry["origin"] == "project"):
                    show(key, "")
            return
        ws = context.workspace()
        print(json.dumps(dict(version=1, project=project.name, projects=ws.config["projects"],
                              modules=modules, repositories=pins(project), **_status(ws)), indent=2))


class Tree(Metadata):
    name = "tree"
    help = "Show module dependencies or their consumers"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        add_project_dir_argument(parser)
        add_resolution_arguments(parser)
        parser.add_argument("--invert", metavar="MODULE")


def workspace_commands() -> list[Command]:
    return [WorkspaceCommand(), Clone(), Lock(), Update(), Metadata(), Tree()]
