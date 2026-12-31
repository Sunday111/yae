# Commands

Use `yae --help` to list commands and `yae <command> --help` for the accepted flags.
Put `-v` or `--verbose` before the command for extra diagnostics.

## Workspaces

| Command | Purpose |
| --- | --- |
| `yae clone URL [ref] [--workspace_dir DIR]` | Clone a project into a workspace. The default destination is `$YAE_DATA_DIR/workspaces/<repository>`. |
| `yae workspace create DIR --project_dir PATH` | Register an existing child or create a worktree in DIR from an external Git checkout. The source defaults to the current directory. |
| `yae workspace add PATH` | Add another project to the current workspace. |
| `yae workspace list` | List registered workspaces and their members. |
| `yae workspace status` | Inspect the workspace and its checkouts. Use `--json` for scripts. |
| `yae workspace sync` | Synchronise workspace dependencies. |
| `yae workspace remove DIR` | Preview removal of a workspace’s managed worktrees. [Review the safeguards](repositories.md#removing-a-workspace) before using `--apply`. |

`clone` and `workspace create`, `add` and `sync` accept `--locked`, `--offline` or `--frozen`.
See [workspaces and locks](repositories.md) for directory layout, shared dependencies and
editor setup. Set `YAE_DATA_DIR` to change the default data directory from `~/yae_data`.

## Dependency management

| Command | Purpose |
| --- | --- |
| `yae lock` | Create a lockfile or reconcile changed declarations. |
| `yae update REPO` | Refresh a repository's locked revision. |
| `yae update REPO --precise REF` | Select a specific revision for one repository. |
| `yae update --all` | Refresh the full dependency set. |
| `yae update --all --dry-run` | Preview changes without writing the lock. |
| `yae metadata --format-version 1` | Emit JSON for scripts and editor integrations. |
| `yae tree` | Inspect module dependencies. Use `--invert MODULE` to find its consumers. |

`lock` and `update` accept `--dry-run` and `--offline`. After changing pins, run `yae workspace sync`.
A refresh of a moving remote ref requires network access.

## Building and running

YAE finds the workspace at or above the current directory. All members share one build directory
at the workspace root. `yae list` shows modules across the workspace and `yae run TARGET` accepts
any workspace executable. Use `-p NAME` to select one member for listing, run lookup or default
build targets. From outside the workspace use `--project_dir PATH` with a registered member.
`yae build --workspace` and `yae test --workspace` make the default workspace scope explicit.
For `lock`, `update`, `metadata`, `tree` and a run without a target, YAE uses the enclosing
member or the sole project of a single-member workspace. Elsewhere, specify `-p NAME`.
To constrain dependency resolution, choose
[`--locked`, `--offline` or `--frozen`](repositories.md#lock-and-update).
Pass YAE flags before targets and application arguments after `--`.

### `yae generate`

Generate each member’s [committed CMake files](generated-cmake.md) and the local workspace root.

### `yae configure`

Generate the CMake files and configure the build directory. Use `--build_dir DIR` to override
the [project defaults](configuration.md). Pass additional CMake options after `--`.

```bash
yae configure --build_dir build-debug -- -DCMAKE_BUILD_TYPE=Debug
```

### `yae build [targets...]`

Configure and build named targets. With no targets, build the union of the selected members’
`default_configuration.build_targets`. If any member in that selection has no defaults, build
CMake’s default target set.

```bash
yae build -p demo --build_dir build-debug demo_app
```

### `yae run [target] [-- args...]`

Build and run the selected executable. An omitted target uses `default_configuration.run_target`,
which must name an executable in the selected member's graph. The process inherits
the directory from which you invoked YAE. On systems with
NVIDIA PRIME, YAE uses `prime-run` or the PRIME environment variables for discrete GPU offload.

```bash
yae run -p demo demo_app -- --help
```

### `yae test`

Configure the workspace, build all default CMake targets and run CTest. Use `-j` or `--jobs` to
set parallel test jobs and `-R` or `--tests-regex` to filter test names. Both `test` and `cleanup`
operate on the entire workspace. They reject `-p`. Use `--project_dir` to locate the workspace
from outside it.

### `yae profile --output DIR [target] [-- args...]`

Build an executable, record Linux `perf` samples and export a profile for
[Speedscope](https://www.speedscope.app). This requires a `perf` package matching the running
kernel. The build honours the project's configuration and `local-config.json`.

The output directory contains a dedicated build by default, `perf.data` and
`profile.linux-perf.txt`. Use `--build_dir` to select another build and `--overwrite` to replace
existing profile files. Sampling options include `--frequency`, `--event`, `--call-graph` and
`--perf`. Default unwinding needs frame pointers. Use `--call-graph dwarf` if the compiler
omits them.

## Inspection and maintenance

### `yae list`

List [project modules](project-model.md#module-origins). Select executables with `-e` or
`--executables`, libraries with `-l` or `--libraries`. Select module origins with `--local`,
`--support`, `--external` or `--all`. Use `--plain` for rows without table formatting.

### `yae git-status`

Report changes and unpushed work in workspace repositories. Add `--all` to include clean checkouts.

### `yae format`

Apply `clang-format -i` to changed C, C++ and CUDA files in a Git worktree. Use
`--repository_dir PATH` to select a repository, `--tool PATH` for a particular formatter or
`--all` for every tracked and non-ignored untracked source file. A package checkout can be
formatted independently of a project.

### `yae tidy [-- args...]`

Run `clang-tidy` on changed translation units. Use `--all` for all translation units and
`--tool PATH` for a specific executable. In a workspace, YAE uses the workspace [compilation database](repositories.md#editor-setup)
by default. Select the consumer's build directory when checking an independent package.

```bash
yae tidy --repository_dir deps/math --build_dir build
```

### `yae cleanup`

Run the CMake `clean` target in the workspace build directory. Use `--build_dir DIR`
to select a different build. YAE checks the source and build paths recorded in `CMakeCache.txt`
before cleaning. Other ignored files and Git submodules are left alone.

### `yae self-test`

Run the [integration test](self-test.md). Use `--yae-root` to select a YAE checkout
containing the test fixtures.
