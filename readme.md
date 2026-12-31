# YAE

YAE manages C++ projects in workspaces. Each project records its dependency revisions in a lockfile.
Projects in one workspace share editable checkouts, so a library change can be built and tested in
each application that uses it.

YAE generates CMake files, builds and runs targets, and exposes the project graph to editors and
scripts. You can also use plain CMake in a populated workspace.

[Get started](documentation/getting-started.md) · [Set up a workspace](documentation/repositories.md) · [Find a command](documentation/commands.md)

## Guides

- **Development** — [Projects, packages and modules](documentation/project-model.md), [editor setup](documentation/repositories.md#editor-setup)
- **Builds** — [Configuration and toolchains](documentation/configuration.md), [generated CMake](documentation/generated-cmake.md)
- **Contributing** — [Self-test and unit tests](documentation/self-test.md), [Bash completion](documentation/getting-started.md#bash-completion)
