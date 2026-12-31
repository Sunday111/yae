# Workspaces and dependency locks

A workspace contains one or more projects and a shared set of dependency checkouts. A project
owns its dependency lock. A workspace chooses which projects you work on together and which
checkout you edit for each shared repository.

## Layout

A workspace with two projects might look like this after configuration.

```text
work/
├── yae_workspace.json
├── .yae/
│   ├── state.json
│   ├── demo.json
│   └── Tools.json
├── compile_commands.json -> demo/build/compile_commands.json
├── demo/
│   ├── yae_project.json
│   ├── yae.lock.json
│   ├── CMakeLists.txt
│   └── build/
├── Tools/
│   ├── yae_project.json
│   └── yae.lock.json
└── deps/
    ├── math/
    └── yae-support/
```

The [getting started guide](getting-started.md#open-a-project) covers cloning, registering an
existing checkout and creating a separate Git worktree. Choose a separate workspace when you
need two independent working copies of a dependency.

The workspace file `yae_workspace.json` records membership and the active project. Projects must be
direct children with distinct names. The names `deps`, `state` and `projects` are reserved.
Workspace directories cannot be nested. Keep the shared [repository store](configuration.md#workspace-storage)
outside the workspace.

```json
{
    "version": 1,
    "projects": ["demo", "Tools"],
    "active_project": "demo",
    "overrides": {}
}
```

The hidden `.yae/` directory contains local checkout state and the per-project maps used by
[generated CMake](generated-cmake.md). Let YAE maintain these files. If two dependencies have
the same repository name, consult the map to find their distinct locations.

## Work with several projects

From the workspace root, register a second project and select it by its directory name. As with
`workspace create`, an existing child is registered in place and an external checkout supplies
a separate worktree. Use `yae workspace list` from anywhere to find registered workspaces.

```bash
yae workspace add ./Tools
yae workspace use Tools
yae workspace status
yae build -p demo
```

The active project supplies the default build context throughout the workspace. Use `-p` to select
a project for a single command. A target name selects a target within that project. This distinction
matters when several applications can build the same library's examples.

Use `yae workspace sync` to bring the workspace checkouts into line with the requested revisions.
Inspect local work with `yae workspace status` before changing revisions. Dependency worktrees
start at a detached commit. Preserve edits on a branch before changing revisions. If a checkout
cannot be moved safely, inspect it for local commits, changes and untracked or ignored files.
Use `yae workspace status --json` for the recorded and actual revisions, branches, local changes
and obsolete checkouts.

## Removing a workspace

Run `yae workspace remove /path/to/work` to preview the managed worktrees for the entire
workspace. Review the list and preserve any work you need. Only repeat the command with
`--apply` when you intend to delete those worktrees.

Removal checks the expected revision, detached HEAD and cleanliness of each managed checkout.
Even ignored files, such as build outputs, can prevent removal. A project registered in place
remains on disk. Removal retires the workspace marker and compilation database link and retains
local records.

## Lock and update

Package manifests declare the refs you want. A project’s `yae.lock.json` records the URL, declared
ref and exact Git commit for each dependency, plus binary artifact checksums by platform.
Commit the lock with the project so a moving branch name does not change a teammate's build.

- Run `yae lock` to create the first lock or reconcile changed manifests. Unchanged dependencies keep their pins.
- Use `yae update --all --dry-run` to inspect proposed changes.
- Use `yae update owner/math` to update one repository, or `yae update owner/math --precise v2.1`
  to choose a particular ref.
- Use `yae update --all` to update the full dependency set.

`--precise` changes the selected commit while retaining the declared ref. A later update without
`--precise` follows the declared ref again. Review the lock diff, run `yae workspace sync` to
apply changed pins and test the affected targets before committing.
Ordinary development builds can use local changes in dependency checkouts. To reproduce a
committed build, select a stricter mode.

| Mode | Behaviour |
| --- | --- |
| `--locked` | Fetch missing inputs as needed. Reject workspace overrides, changed dependency commits and local dependency edits. |
| `--offline` | Use locally available dependency data without network access. |
| `--frozen` | Combine locked and offline operation. |

## Shared dependency conflicts

One checkout cannot simultaneously hold two different locked revisions. Compare the entries
for the repository in each project’s `yae.lock.json`. To test the version selected by `demo`
across the workspace, set the following field in `yae_workspace.json`.

```json
{
    "overrides": {
        "owner/math": { "from_project": "demo" }
    }
}
```

Alternatively, use `"owner/math": { "ref": "feature-branch" }` to try a named revision.
Use one selector per repository. Run `yae workspace sync` after editing an override. Ordinary
builds reuse a resolved ref until you sync again. A local override expresses a workspace choice. To make the
choice reproducible for other developers, update each affected project's lock and remove the
override before checking the locked build.

## Continuous integration

Check out the project at `work/demo`, including its committed lockfile. Install YAE separately.
Run these commands from `work` in a fresh job with network access for initial setup.

```bash
yae workspace create . --project_dir ./demo --locked
yae build --frozen
```

A frozen build needs all locked inputs available locally. If a dependency is missing, populate
the workspace in locked mode before the offline step. These switches govern YAE dependency
resolution. Build tools, the uv launcher and commands in the project may have their own network
requirements.

## Editor setup

Open the **workspace directory** so the project and the sources under `deps/` are visible to
the same editor. From its root, select and configure the project whose compiler flags you need.

```bash
yae workspace use demo
yae configure
readlink compile_commands.json
```

YAE maintains a relative `compile_commands.json` symlink at the workspace root pointing to the
active project's compilation database. With the default build directory the target is
`demo/build/compile_commands.json`. Keep `CMAKE_EXPORT_COMPILE_COMMANDS` enabled. If the target
is missing, configure that project first.

A shared header may be compiled with different flags by different applications. Switch with
`yae workspace use Tools`, configure that project and reload the language server if it still
shows diagnostics from the previous context. For clients that require an explicit compilation
database directory, select the workspace root.

## Inspect the graph

`yae tree` starts at project modules and follows dependencies. Use `yae tree --invert math` to
follow consumers of the `math` module. A repeated module carries `(*)` and its subtree is shown
only once. A module name can differ from the repository name used by `yae update`.

For editor integrations select the project and request versioned JSON.

```bash
yae metadata -p demo --format-version 1
```

The `project` field names the selected project. `projects` and `active_project` describe workspace
membership and the current editor context. `modules` gives each module’s path, kind, origin and
dependencies. `repositories` contains the project’s pins. Compare them with `checkouts` and
`overrides` to see what is actually in use.
