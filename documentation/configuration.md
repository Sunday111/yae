# Configuration

Build and configure behavior comes from `default_configuration` in `yae_project.json`, optionally overlaid with
machine-specific settings in `local-config.json`.

## `default_configuration`

Committed project defaults, read by `configure`, `build`, `run`, and `profile`:

```json
{
    "default_configuration": {
        "build_dir": "build",
        "build_targets": ["demo_app"],
        "run_target": "demo_app",
        "yae-toolchain": {
            "compiler": "clang",
            "linker": "mold",
            "cpplib": "llvm-static"
        },
        "cmake_definitions": {
            "CMAKE_BUILD_TYPE": "Release"
        }
    }
}
```

| Key | Used by | Meaning |
| --- | --- | --- |
| `build_dir` | configure, build, run, profile, tidy | Build directory (relative paths resolve against the workspace root). Overridable with `--build_dir`. |
| `generator` | configure | Optional CMake generator (`-G`); defaults to `Ninja`. |
| `build_targets` | build | Default targets when `yae build` is given none. |
| `run_target` | run, profile | Default executable for `yae run` and `yae profile`. |
| `cmake_definitions` | configure | `-D<name>=<value>` cache definitions. |
| `environment` | configure | Environment variables for the configure process. |
| `yae-toolchain` | configure | Override the default YAE-generated CMake toolchain; see below. |

YAE enables `CMAKE_EXPORT_COMPILE_COMMANDS` by default. Set it to `OFF` in `cmake_definitions` to disable it.

**Value substitution:** `${project_dir}` in a value is replaced with the project's absolute path.

## YAE toolchains

`yae-toolchain` selects a compiler, linker, and optionally a statically linked C++ standard library:

```json
{
    "yae-toolchain": {
        "compiler": "clang",
        "linker": "mold",
        "cpplib": "llvm-static"
    }
}
```

`compiler` accepts `clang`, `gcc`, or an exact version such as `clang-22` or `gcc-15`. For an unversioned compiler,
YAE first uses the corresponding unversioned C/C++ pair. If either is unavailable, it selects the highest installed
matching versioned pair. `linker` accepts `mold`, `lld`, or `ld`.

When a project enables CUDA under a Clang toolchain, YAE uses that same resolved Clang C++ executable as the CUDA
frontend. This keeps version fallback and the selected C++ standard library consistent across C++ and CUDA translation
units.

`cpplib` accepts `llvm-static` for static libc++ and libc++abi, or `gcc-static` for static libstdc++. When omitted,
the compiler's default C++ standard library is used; GCC therefore uses dynamically linked libstdc++ by default.
The static runtime selection applies to executables and shared libraries unless they request
[`CppRuntime: Shared`](project-model.md#shared-libraries).
After changing toolchain settings, configure a fresh build directory.
The standard library family applies to both C++ and Clang CUDA compilation. Static standard-library overrides require Clang. When
`yae-toolchain` is omitted, YAE uses its shipped
`default_toolchain.json`, which selects GCC, dynamic libstdc++, and GNU `ld`.

NVIDIA's x86 CUDA headers do not support libc++. Projects compiling CUDA for x86 hosts therefore use `gcc-static`
rather than `llvm-static` when selecting a static C++ standard library.

YAE stores generated toolchain files under `$YAE_DATA_DIR/.yae/toolchains` and passes the selected file to
CMake. Toolchain settings therefore do not affect committed generated `CMakeLists.txt` files. Adding, removing, or
changing `yae-toolchain` requires a fresh build directory because CMake fixes its toolchain while initializing a build
tree. An explicit `CMAKE_TOOLCHAIN_FILE` bypasses the shipped default and cannot be combined with `yae-toolchain`.
If a member sets `CMAKE_TOOLCHAIN_FILE` in `cmake_definitions`, all members must specify the same
file. Each relative path resolves from the directory of the member that declares it.

## `local-config.json`

Machine-specific overrides live next to `yae_project.json` in `local-config.json` (which you typically keep
git-ignored). Its contents are merged into `default_configuration`, so you can override just the keys you need:

```json
{
    "cmake_definitions": {
        "CMAKE_C_COMPILER": "/custom/clang"
    }
}
```

You may nest the overrides under a `default_configuration` key or place them at the top level.

## Workspace storage

`YAE_DATA_DIR` defaults to `~/yae_data`. It holds shared Git object storage under `repositories/`,
verified binary archives under `artifacts/`, workspace registrations and generated toolchains
under `.yae/`, and the default `workspaces/` directory.
The [workspace](repositories.md) itself contains project directories and editable dependency worktrees
under `deps/`. Keep the object store in place while using those worktrees.

## Pinning the support package

By default YAE uses `https://github.com/Sunday111/yae-support main`. Pin a specific ref in `yae_project.json`:

```json
{
    "yae_support": { "link": "https://github.com/Sunday111/yae-support v0.1.0" }
}
```

A plain string is also accepted:

```json
{
    "yae_support": "https://github.com/Sunday111/yae-support v0.1.0"
}
```

See [Generated CMake → the support package](generated-cmake.md#the-support-package) for what it provides.
