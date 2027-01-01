# Project Model

A YAE project is a directory with a `yae_project.json` file and one or more `*.package.json` files. Packages point at
module directories, and modules (`*.module.json`) describe libraries, executables, or git-cloned CMake dependencies.

Each project belongs to a [workspace](repositories.md) and commits its own `yae.lock.json` alongside
the generated `CMakeLists.txt` files. [Plain CMake](generated-cmake.md) can build a populated workspace.

## `yae_project.json`

The project root file.

```json
{
    "name": "demo",
    "cpp": { "standard": "20" },
    "enable_lto_globally": true,
    "yae_support": { "link": "https://github.com/Sunday111/yae-support main" },
    "default_configuration": {
        "build_dir": "build",
        "build_targets": ["demo_app"],
        "run_target": "demo_app",
        "cmake_definitions": { "CMAKE_BUILD_TYPE": "Release" }
    }
}
```

| Key | Meaning |
| --- | --- |
| `name` | CMake project name. For a worktree created from an external checkout this also names the new project directory. |
| `cpp.standard` | C++ standard (e.g. `"20"`). |
| `enable_lto_globally` | Optional. Enable/disable link-time optimization for the whole project. |
| `build_options` | Optional. Fix declared boolean options for every build of this project. See [Optional modules](#optional-modules). |
| `yae_support` | Optional. Pin the support package — see [Configuration](configuration.md#pinning-the-support-package). |
| `default_configuration` | Build/configure defaults — see [Configuration](configuration.md). |

## `*.package.json`

A package names a module directory and declares package dependencies (fetched from GitHub).

```json
{
    "modules_dir": "src",
    "dependencies": {
        "packages": [
            { "link": "https://github.com/owner/math main", "packages": ["math"] }
        ]
    }
}
```

- `modules_dir` — directory (relative to the package file) that is searched recursively for `*.module.json` files.
- `dependencies.packages[].link` — a GitHub link (`<url> [ref]`, `ref` defaults to `main`) providing one or more named
  packages, listed in `packages[]`.

YAE always injects the [`yae-support`](generated-cmake.md#the-support-package) package as an implicit dependency.

## `*.module.json`

A module is a library, executable, or git-cloned dependency. The file name (minus `.module.json`) is the module name.

```json
{
    "ModuleType": "Executable",
    "Dependencies": {
        "Public": ["math"],
        "Private": []
    },
    "CopyDirectoriesAfterBuild": ["content"]
}
```

### Multiple targets from the same sources

A local manifest can use `Targets` instead of a top-level `ModuleType`. One target must
match the manifest stem. For example, `world.module.json` can define two libraries.

```json
{
    "Dependencies": {"Public": ["math"]},
    "CopyDirectoriesAfterBuild": ["content"],
    "ExtraCMakeFiles": ["variants"],
    "Targets": {
        "world": {"ModuleType": "Library"},
        "world_debug": {
            "ModuleType": "Library",
            "BuildOption": "WITH_DEBUG_WORLD",
            "Dependencies": {"Private": ["diagnostics"]}
        }
    }
}
```

Build either target by name or both with `yae build world world_debug`. Targets
are workspace-wide names. Each compiles the common sources independently.
Ninja detects added, renamed and removed sources. Content is staged once per
manifest when either target builds. Disabling one target leaves the other available.

Use `Library`, `SharedLibrary` or `Executable` for each entry. Target settings override common
`BuildOption`, `EnableLTO`, `EnableTesting` and `CompressDebugInfo` values.
Dependencies append to each visibility group, with duplicates removed. A dependency
cannot be both public and private. Keep directory settings, content and hooks
at the top level. GitClone and Binary use single-target manifests.

The common hook runs once after the enabled targets are declared. For example,
`variants.cmake` can customise one target.

```cmake
if(TARGET world_debug)
    target_compile_definitions(world_debug PRIVATE WORLD_DEBUG)
    file(CONFIGURE OUTPUT wrapper.cpp CONTENT "int debug_level() { return 1; }")
    target_sources(world_debug PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/wrapper.cpp")
endif()
```

Use `yae list --details` or `yae metadata --format-version 1` to inspect manifest
paths and merged dependencies. Hooks can read the `SOURCE_DIR`, `YAE_MANIFEST`,
`YAE_PUBLIC_DEPENDENCIES` and `YAE_PRIVATE_DEPENDENCIES` properties on these targets.
Dependency properties omit targets disabled by build options. If dependencies
between directories run in both directions, defer cross-directory inspection
until the root project has declared every target.

### Module types

| `ModuleType` | Meaning |
| --- | --- |
| `Library` | A static library (or an `INTERFACE` library if it has no `.cpp` sources). |
| `SharedLibrary` | A shared binary. A hook can add its only translation unit. |
| `Executable` | An executable target. |
| `GitClone` | An external CMake dependency fetched from Git and added via `add_subdirectory`. |
| `Binary` | A prebuilt package selected by host platform. Each `Artifacts` entry supplies a `Url` and `Sha256`. |

### Shared libraries

Use the manifest target name for a shared library. Omit `TargetName`.
Declare a shared library on its own or build two variants from one manifest.
For example, use this in `counter.module.json`.

```json
{
    "Targets": {
        "counter": {"ModuleType": "Library"},
        "counter_shared": {"ModuleType": "SharedLibrary", "CppRuntime": "Shared"}
    }
}
```

Link the selected target through ordinary public or private dependencies.
CMake generates an export header for each shared target during configuration.
Symbols and inline functions have hidden visibility by default. Mark public declarations explicitly.

```cpp
#include <counter_shared/export.hpp>
COUNTER_SHARED_API int next_value();
```

The macro uses the upper-case target name with punctuation replaced by underscores.
CMake supplies the producer definition privately. Static siblings publish
`COUNTER_SHARED_STATIC` to make the annotation empty, even with the shared target disabled.
Building the static consumer alone does not build the shared variant.

Enabled shared libraries turn on position-independent compilation and relative
build-tree runtime paths. On Linux, keep `build/bin` and `build/lib` together when relocating.
Set `"CppRuntime": "Shared"` on the executable and shared libraries when the workspace selects a static runtime. This keeps the
same standard library family. Other executables follow the toolchain default.

### Common fields

| Field | Applies to | Meaning |
| --- | --- | --- |
| `Dependencies.Public` / `Dependencies.Private` | library, executable | Names of modules linked publicly/privately. |
| `CopyDirectoriesAfterBuild` | library, executable | Directories staged next to the built binary (e.g. `content`) — see [below](#copying-directories-after-build). |
| `ExtraCMakeFiles` | library, executable | Extra `.cmake` files to `include()` for the target. |
| `TargetName` | library, executable | Override the CMake target name (defaults to the module name). |
| `EnableTesting` | library, executable | Enable CTest / GoogleTest discovery for the target. |
| `EnableLTO` | library, executable | Force LTO on/off for this target. |
| `CompressDebugInfo` | executable | Compress debug information in the linked executable. Defaults to `true`; prefers zstd and falls back to zlib when supported by the linker. |
| `CMakeOptions` | any | CMake `option()`s set before adding the module. |
| `BuildOption` | any | Name of a boolean CMake option controlling whether this module participates in the build. |

### Optional modules

Give modules that belong to the same optional feature a shared `BuildOption`. For example, a library module can declare

```json
{
    "ModuleType": "Library",
    "BuildOption": "WITH_AUDIO"
}
```

YAE declares `WITH_AUDIO` once at the root with default `ON`. Turning it off omits the module, its CMake hooks,
its staged content and generated links to it. Code that links an optional dependency must also work without it.
Mark each feature-specific dependency and test explicitly. An unmarked dependency can still serve other modules.
Modules adding the same Git checkout as a subdirectory must agree on its option.

For a single build directory, use `yae configure -- -DWITH_AUDIO=OFF`. CMake remembers the value in its cache.
YAE fetches dependencies before CMake sees this flag, so the same generated files can be used with either setting.

To omit the dependency fetch as well, set the top-level `build_options` key in `yae_project.json` and regenerate.

```json
{
    "name": "demo",
    "cpp": { "standard": "23" },
    "build_options": { "WITH_AUDIO": false }
}
```

Each key must be a CMake identifier declared by a module in `BuildOption` or `CMakeOptions`. Use letters, digits
and underscores, start with a letter or underscore and avoid boolean constants such as `ON`. A project value takes
precedence over cached values and `-D`. Remove the key to restore the build directory's choice. YAE skips downloads
of `GitClone` and `Binary` modules gated by a project value of `false`. It still resolves package manifests and checks
the full dependency graph. When the selected dependencies change, run `yae lock` in the project’s workspace
to reconcile the lockfile. Shared modules generate the same CMake files for all consuming projects.

### Copying directories after build

Each directory listed in `CopyDirectoriesAfterBuild` is staged next to the built binary, under
`<build>/bin/<directory name>`.

Each module stages its own directories, using `scripts/stage_directories.py` from `yae-support`.
Generated projects therefore need a Python interpreter to build, but not yae.

**Building a target stages what that target needs, and nothing else** — its own content plus the
content of everything it links. A module outside the build does not put its files in the output
directory. (Content staged by an *earlier* build of another target stays where it is; the output
directory is not wiped to match the target you last built.)

Several modules usually stage into the same destination — a library ships its shaders and every
example that uses it ships its own. Each module records what it staged in the build's shared staging
state, which is what lets it remove a file whose source was deleted without touching files another
module staged into the same place. Anything no module staged, including files left there by hand,
is left alone.

Only the source directories are baked into the generated CMake, and they change only when a module
declares a different one. The files themselves are searched at build time, so adding, editing or
deleting one takes effect on the next build with no re-configure.

The generated project reconciles that shared ownership state before staging. It scans every active
source directory first, so moving a destination path from one module to another does not depend on
which target builds first. Files owned by a module no longer in the project are removed, including
when the final staging module disappears. Existing per-module manifests from older generated build
trees are absorbed on the first build. If two active modules provide the same destination path, the
build fails before changing any staged file or manifest. Building only one target does not retire
other modules: every staging module still generated by the project remains an active owner.

Staging compares file contents rather than timestamps. A source restored with an older or unchanged
timestamp is still restaged when its contents differ, and an in-place edit under the build directory
is restored from the declared source on the next build.

### GitClone fields

| Field | Meaning |
| --- | --- |
| `GitUrl` / `GitTag` | Repository URL and ref to fetch. |
| `LocalPath` | Logical path for a non-GitHub dependency. GitHub dependencies derive their identity from the URL. See [workspace layout](repositories.md#layout). |
| `CMakeFilePath` | Subdirectory containing the dependency's `CMakeLists.txt`, if not at its root. |

Source files under a module directory are discovered by suffix: `.cpp`/`.hpp` (C++) and `.cu` (CUDA). A library with
no `.cpp` files becomes an `INTERFACE` library.

## Module origins

`yae list` groups modules by origin:

- **project** — declared by your project's own packages.
- **support** — provided by the injected `yae-support` package.
- **external** — provided by fetched (cloned) package dependencies.

See [`yae list`](commands.md#yae-list).
