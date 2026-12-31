# Generated CMake

YAE generates the project's root and module `CMakeLists.txt` files from its
[manifests](project-model.md). Edit the manifests and run [`yae generate`](commands.md#yae-generate)
to refresh the files. Commit the resulting CMake alongside the project lockfile.

## Building without YAE

Start with a populated [workspace](repositories.md). The project source tree, generated CMake files,
support package, dependency checkouts and any required binary artifacts must all be present. A Git
checkout of the project alone is insufficient. CMake uses the existing files on disk. It cannot
resolve refs or check that the files match the lock.

For a project named `demo`, run from the workspace root.

```bash
cmake -S demo -B demo/build -G Ninja -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
cmake --build demo/build --parallel
```

Supply any project-specific compiler settings, build configuration and environment to CMake.
Use a fresh build directory when changing toolchains. If the workspace moves, regenerate build
directories containing absolute paths.

Generated CMake reads `.yae/<project-directory>.json` in the workspace root to map logical dependency
keys to the actual project or dependency directories. Preserve that map and its relative paths,
including the short checkout names under `deps/`. If the map is absent or stale, run `yae configure`
for the affected project. A successful CMake configure writes `<build>/yae-repositories.json` with
the absolute paths of enabled repositories, for tools such as packagers.

To prepare a fresh machine, use the
[locked build procedure](repositories.md#continuous-integration) first.

Projects using `CopyDirectoriesAfterBuild` need Python 3.12 or newer. CMake discovers the interpreter
on the build host. See [content staging](project-model.md#copying-directories-after-build).

## The support package

YAE injects [yae-support](https://github.com/Sunday111/yae-support) as an implicit package dependency.
It supplies CMake utilities, built-in module declarations and staging scripts. The generated root
sets `YAE_SUPPORT_ROOT` and adds its `cmake/` directory to `CMAKE_MODULE_PATH`. The project can
[select a support ref](configuration.md#pinning-the-support-package).

## Layout of generated output

- Executables go under `<build>/bin` and archives and libraries under `<build>/lib`.
- CMake creates module build directories under `<build>/yae_modules`.
- Each module's `<target>_copy_files` target stages its declared directories beside the executable.
