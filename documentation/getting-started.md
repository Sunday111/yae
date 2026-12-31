# Getting started

## Requirements

Install Git, [uv](https://docs.astral.sh/uv/), CMake 3.29 or newer, Ninja and a C++ toolchain.
CUDA projects also require the CUDA toolkit. Projects that stage content need Python 3.12 or newer
available to CMake, including when you build without the YAE launcher.

The launcher uses uv to run the Python package from this checkout. By default it keeps the virtual
environment in `.venv` and the uv cache in `.cache/uv` beside the launcher.

## Install the launcher

Run this once from the directory where you keep tools.

```bash
git clone https://github.com/Sunday111/yae
mkdir -p "$HOME/.local/bin"
ln -s "$PWD/yae/yae" "$HOME/.local/bin/yae"
```

If needed, add the following line to your shell profile and run it in the current shell.

```bash
export PATH="$HOME/.local/bin:$PATH"
```

Check the installation with `yae --help`.

## Try the bundled example

From the YAE checkout, copy the [minimal project](../tests/fixtures/minimal_project) into
a new temporary workspace. This leaves your own projects untouched.

```bash
work=$(mktemp -d)
cp -R tests/fixtures/minimal_project "$work/demo"
cd "$work"
yae workspace create . --project_dir ./demo
yae lock
yae workspace sync
yae run
```

The example builds a library and an executable, then stages content alongside the executable.
Try `yae list` to see the targets and `yae workspace status` to inspect the workspace.

## Open a project

Choose one of the following starting points. The examples assume a project named `demo`.
Substitute your own repository URL and paths.

### Clone a project

```bash
yae clone https://github.com/owner/demo --workspace_dir "$HOME/work/demo"
cd "$HOME/work/demo"
```

Omit `--workspace_dir` to use `$YAE_DATA_DIR/workspaces/demo`. The default data directory is
`~/yae_data`. The default ref is `main`. Supply a branch or tag after the URL to select another
revision. The project directory takes the repository name.

### Use a checkout inside a workspace

For a checkout at `~/work/demo/demo` containing `yae_project.json`, register it in place.

```bash
cd "$HOME/work/demo"
yae workspace create . --project_dir ./demo
```

### Work from a checkout elsewhere

```bash
yae workspace create "$HOME/work/demo" --project_dir /path/to/source
cd "$HOME/work/demo"
```

YAE creates a Git worktree from the source's committed state. Save any changes you want in the
new worktree in a commit first. The directory name comes from `name` in `yae_project.json` and
keeps its original case. Continue work in the workspace copy. Both cloned and imported projects
start at a detached commit. Create a branch there before committing your changes.

## Build and run

For a project without a lockfile, run `yae lock` once and review the resulting `yae.lock.json`.
Commit it with the project. If a lockfile is already present, use it for the first build.
After creating or changing a lock, run `yae workspace sync` to populate the worktrees.

```bash
yae workspace status
yae build
yae run
```

`build` generates the CMake files, configures the build directory and builds the default targets.
`run` builds and starts the default executable. Use `yae list --executables` to find a target
if the project has no default executable.

Commit generated `CMakeLists.txt` files alongside the manifests that define them. See
[workspaces and locks](repositories.md) for reproducible builds and [the command reference](commands.md)
for target selection and passing arguments.

## Bash completion

With `bash-completion` installed, run this from the YAE tool checkout.

```bash
completion_dir="${XDG_DATA_HOME:-$HOME/.local/share}/bash-completion/completions"
mkdir -p "$completion_dir"
ln -s "$PWD/completions/yae.bash" "$completion_dir/yae"
```

Bash loads the script when you complete `yae`. It offers commands, flags, directories and fixed choices.
To refresh an existing shell, run `source "$completion_dir/yae"`. After changing the argument parser,
regenerate the script from the tool checkout with `uv run python -m yae.completion > completions/yae.bash`.
