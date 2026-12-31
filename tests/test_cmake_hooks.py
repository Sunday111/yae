import json
import subprocess
from pathlib import Path

import pytest

from yae.cmake_project import generate_project_files
from yae.global_context import GlobalContext
from yae.module import Module
from yae.module_registry import ModuleRegistry
from yae.package import Package
from yae.resolver import ModuleOrigin
from yae.resolver import ResolvedProject


@pytest.mark.parametrize(
    ("module_type", "generate_cmake"),
    [("Library", True), ("Executable", True), ("Library", False), ("GitClone", True)],
)
@pytest.mark.parametrize("add_subdirectory", [True, False])
def test_module_hook_runs_once_in_its_expected_scope(
    tmp_path: Path, module_type: str, generate_cmake: bool, add_subdirectory: bool
) -> None:
    project = tmp_path / "project"
    module_dir = project / "modules" / "example"
    module_dir.mkdir(parents=True)
    repositories = tmp_path / "deps"
    (project / "yae_project.json").write_text(
        json.dumps({"name": "hook_test", "cpp": {"standard": "23"}}), encoding="utf-8"
    )
    support_manifest = project / "yae-support.package.json"
    support_manifest.write_text("{}", encoding="utf-8")
    cmake_dir = project / "cmake"
    cmake_dir.mkdir()
    (cmake_dir / "set_compiler_options.cmake").write_text(
        "function(set_generic_compiler_options target access)\nendfunction()\n", encoding="utf-8"
    )
    manifest = module_dir / "example.module.json"
    manifest.write_text(
        json.dumps({
            "ModuleType": module_type,
            "GenerateCMakeFile": generate_cmake,
            "CMakeAddSubdirectory": add_subdirectory,
            "CompressDebugInfo": False,
            "ExtraCMakeFiles": ["hook"],
            "GitUrl": "https://github.com/example/dependency",
            "GitTag": "main",
        }),
        encoding="utf-8",
    )
    module = Module(manifest)
    generated = module_type != "GitClone" and generate_cmake
    expected_scope = module_dir if generated and add_subdirectory else project
    (module_dir / "hook.cmake").write_text(
        'add_custom_target(hook_marker)\n'
        f'if(NOT CMAKE_CURRENT_SOURCE_DIR STREQUAL "{expected_scope.as_posix()}")\n'
        '    message(FATAL_ERROR "Hook ran in the wrong scope")\n'
        'endif()\n',
        encoding="utf-8",
    )
    if module_type == "Executable":
        (module_dir / "main.cpp").write_text("int main() {}\n", encoding="utf-8")
    if not generated:
        source_dir = repositories / "vendor" if module_type == "GitClone" else module_dir
        source_dir.mkdir(parents=True, exist_ok=True)
        (source_dir / "CMakeLists.txt").write_text("add_library(example INTERFACE)\n", encoding="utf-8")
    registry = ModuleRegistry()
    registry.add_one(module)
    resolved = ResolvedProject(
        GlobalContext(project),
        [Package(support_manifest)],
        registry,
        {module.name: ModuleOrigin.PROJECT},
    )

    if module_type == "GitClone":
        resolved.context.checkout_paths[module.local_path] = source_dir
        (tmp_path / ".yae").mkdir()
        (tmp_path / ".yae/project.json").write_text(
            json.dumps({module.local_path.as_posix(): "deps/vendor"}), encoding="utf-8"
        )
    generate_project_files(project, resolved_project=resolved)

    result = subprocess.run(
        [
            "cmake", "-S", str(project), "-B", str(tmp_path / "build"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    result = subprocess.run(
        ["cmake", "--build", str(tmp_path / "build"), "--target", "hook_marker"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_workspace_map_selects_enabled_repositories_and_tracks_relocation(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace with spaces"
    project = workspace / "checkout"
    project.mkdir(parents=True)
    (project / "yae_project.json").write_text('{"name":"game","cpp":{"standard":"23"}}', encoding="utf-8")
    support = workspace / "deps/support"
    (support / "cmake").mkdir(parents=True)
    (support / "cmake/set_compiler_options.cmake").write_text(
        "function(set_generic_compiler_options target access)\nendfunction()\n", encoding="utf-8"
    )
    support_manifest = support / "yae-support.package.json"
    support_manifest.write_text("{}", encoding="utf-8")
    library = workspace / "shared-member"
    library.mkdir()
    manifest = library / "shared.module.json"
    manifest.write_text('{"ModuleType":"Library"}', encoding="utf-8")
    (library / "shared.hpp").touch()
    vendor = project / "vendor.module.json"
    vendor.write_text(json.dumps({
        "ModuleType": "GitClone", "BuildOption": "USE_VENDOR",
        "GitUrl": "https://github.com/owner/vendor", "GitTag": "v1.2",
    }), encoding="utf-8")
    registry = ModuleRegistry()
    registry.add([Module(manifest), Module(vendor)])
    ctx = GlobalContext(project)
    ctx.checkout_paths = {Path("owner/support/main"): support, Path("owner/library/main"): library}
    resolved = ResolvedProject(
        ctx, [Package(support_manifest)], registry,
        {"shared": ModuleOrigin.EXTERNAL, "vendor": ModuleOrigin.PROJECT},
    )
    mapping = workspace / ".yae/checkout.json"
    mapping.parent.mkdir()
    entries = {key.as_posix(): path.relative_to(workspace).as_posix() for key, path in ctx.checkout_paths.items()}
    mapping.write_text(json.dumps(entries), encoding="utf-8")
    generate_project_files(project, resolved_project=resolved)
    root = project / "CMakeLists.txt"
    assert str(workspace) not in root.read_text(encoding="utf-8")
    assert "shared-member" not in root.read_text(encoding="utf-8")
    generated = [root, library / "CMakeLists.txt"]
    before = [path.stat().st_mtime_ns for path in generated]
    generate_project_files(project, resolved_project=resolved)
    assert [path.stat().st_mtime_ns for path in generated] == before

    build = workspace / "build"
    output = build / "yae-repositories.json"

    def configure(enabled: bool) -> None:
        subprocess.run(["cmake", "-S", project, "-B", build, f"-DUSE_VENDOR={'ON' if enabled else 'OFF'}"], check=True)
        expected = {key: str(workspace / path) for key, path in entries.items() if enabled or key != "owner/vendor/v1.2"}
        assert json.loads(output.read_text(encoding="utf-8")) == expected

    configure(False)
    for checkout in ("deps/vendor", "local-vendor"):
        path = workspace / checkout
        path.mkdir()
        (path / "CMakeLists.txt").write_text("add_library(vendor INTERFACE)\n", encoding="utf-8")
        entries["owner/vendor/v1.2"] = checkout
        mapping.write_text(json.dumps(entries), encoding="utf-8")
        configure(True)
    configure(False)


def test_binary_package_is_rediscovered_when_checkout_changes(tmp_path: Path) -> None:
    from yae.system_triple import current_system_triple

    project = tmp_path / "game"
    project.mkdir()
    (project / "yae_project.json").write_text('{"name":"game","cpp":{"standard":"23"}}', encoding="utf-8")
    support_manifest = project / "yae-support.package.json"
    support_manifest.write_text("{}", encoding="utf-8")
    triple = current_system_triple()
    for location in ("deps/sdk", "other-sdk"):
        sdk = tmp_path / location
        package = sdk / ".prebuilt" / triple
        package.mkdir(parents=True)
        (sdk / "sdk.module.json").write_text(json.dumps({
            "ModuleType": "Binary", "Artifacts": {triple: {"Url": "unused", "Sha256": "unused"}},
        }), encoding="utf-8")
        (package / "sdkConfig.cmake").write_text(
            f'file(WRITE "${{CMAKE_BINARY_DIR}}/sdk.txt" "{location}")\n', encoding="utf-8"
        )
    ctx = GlobalContext(project)
    ctx.checkout_paths = {Path("owner/sdk/main"): tmp_path / "deps/sdk"}
    registry = ModuleRegistry()
    registry.add_one(Module(tmp_path / "deps/sdk/sdk.module.json"))
    resolved = ResolvedProject(ctx, [Package(support_manifest)], registry, {"sdk": ModuleOrigin.EXTERNAL})
    generate_project_files(project, resolved_project=resolved)
    mapping = tmp_path / ".yae/game.json"
    mapping.parent.mkdir()
    build = tmp_path / "build"
    for location in ("deps/sdk", "other-sdk"):
        mapping.write_text(json.dumps({"owner/sdk/main": location}), encoding="utf-8")
        subprocess.run(["cmake", "-S", project, "-B", build], check=True)
        assert (build / "sdk.txt").read_text(encoding="utf-8") == location
