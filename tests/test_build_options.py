import json
from pathlib import Path
import subprocess

import pytest

from yae.cmake_project import generate_project_files
from yae.errors import ModuleGraphError
from yae.module import Module
from yae.repository_fetcher import RepositoryFetcher


def write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize("name", [False, None, 42, "", "1_OPTION", "two words", "OPTION)", "OFF"])
def test_invalid_module_option(tmp_path: Path, name: object) -> None:
    path = tmp_path / "app.module.json"
    write(path, {"ModuleType": "Library", "BuildOption": name})
    with pytest.raises(ModuleGraphError, match="option"):
        Module(path)


@pytest.mark.parametrize("options", [None, [], {"FEATURE": 0}, {"FEATURE": "off"}, {"bad key": True}, {"TYPO": False}])
def test_invalid_project_options(tmp_path: Path, options: object) -> None:
    project = tmp_path / "project"
    write(project / "yae_project.json", {"name": "demo", "cpp": {"standard": "23"}, "build_options": options})
    write(project / "yae-support.package.json", {})
    write(project / "lib/lib.module.json", {"ModuleType": "Library", "BuildOption": "FEATURE"})
    with pytest.raises(ModuleGraphError, match="option"):
        generate_project_files(project, tmp_path / "repos")


def test_shared_module_is_independent_of_build_options(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / "project"
    build = tmp_path / "build"
    repos = tmp_path / "repos"
    config = {"name": "demo", "cpp": {"standard": "20"}}
    write(project / "yae_project.json", config)
    write(project / "yae-support.package.json", {})
    write(project / "vendor/vendor.module.json", {
        "ModuleType": "GitClone", "GitUrl": "https://github.com/example/vendor", "GitTag": "main",
        "BuildOption": "WITH_VENDOR", "CMakeModularTargets": ["Vendor::core", "Vendor::io"],
        "ExtraCMakeFiles": ["vendor_hook"],
    })
    (project / "vendor/vendor_hook.cmake").write_text(
        'if(NOT TARGET vendor)\n  message(FATAL_ERROR "Vendor hook without vendor")\nendif()\n'
        'target_compile_definitions(vendor INTERFACE FROM_VENDOR)\n', encoding="utf-8",
    )
    write(project / "addon/addon.module.json", {"ModuleType": "Library", "BuildOption": "WITH_VENDOR"})
    (project / "addon/addon.hpp").touch()
    write(project / "app/app.module.json", {
        "ModuleType": "Executable", "CompressDebugInfo": False, "CMakeOptions": {"APP_UI": True},
        "Dependencies": {"Public": ["addon"], "Private": ["vendor"]},
        "ExtraCMakeFiles": ["check"],
    })
    (project / "app/check.cmake").write_text(
        'if(WITH_VENDOR AND APP_UI)\n  target_compile_definitions(app PRIVATE EXPECT_VENDOR)\n'
        'elseif(WITH_VENDOR OR APP_UI OR TARGET addon OR TARGET vendor)\n'
        '  message(FATAL_ERROR "Mismatched project options or targets")\nendif()\n', encoding="utf-8",
    )
    (project / "app/main.cpp").write_text(
        '#if defined(FROM_VENDOR) != defined(EXPECT_VENDOR)\n#error Incorrect dependency\n#endif\nint main() {}\n',
        encoding="utf-8",
    )
    (project / "cmake").mkdir()
    (project / "cmake/set_compiler_options.cmake").write_text(
        "function(set_generic_compiler_options target access)\nendfunction()\n", encoding="utf-8",
    )
    fetched = []

    def ensure(self, path, url, tag):
        fetched.append(path)
        repo = repos / path
        repo.mkdir(parents=True)
        (repo / "CMakeLists.txt").write_text(
            "add_library(vendor INTERFACE)\nadd_library(Vendor::core ALIAS vendor)\n"
            "add_library(Vendor::io ALIAS vendor)\n", encoding="utf-8",
        )
        return True

    monkeypatch.setattr(RepositoryFetcher, "ensure", ensure)

    def compile_app(*flags: str) -> None:
        subprocess.run(["cmake", "-S", project, "-B", build, f"-DYAE_CLONED_REPOSITORIES_DIR={repos}", *flags],
                       check=True)
        subprocess.run(["cmake", "--build", build, "--target", "app"], check=True)

    write(project / "yae_project.json", {**config, "build_options": {"WITH_VENDOR": False, "APP_UI": False}})
    generate_project_files(project, repos)
    assert not fetched
    compile_app("-DWITH_VENDOR=ON", "-DAPP_UI=ON")
    app = (project / "app/CMakeLists.txt").read_bytes()

    write(project / "yae_project.json", config)
    generate_project_files(project, repos)
    assert fetched == [Path("example/vendor/main")]
    assert app == (project / "app/CMakeLists.txt").read_bytes()
    root = (project / "CMakeLists.txt").read_text(encoding="utf-8")
    assert root.count('option(WITH_VENDOR "" ON)') == 1
    assert root.index("option(WITH_VENDOR") < root.index("add_subdirectory(")
    vendor = next(block for block in root.split("\n\n") if "vendor_hook.cmake" in block)
    assert "if(WITH_VENDOR)" in vendor and "add_subdirectory(" in vendor and vendor.endswith("endif()")
    compile_app("-UWITH_VENDOR", "-UAPP_UI")
    compile_app("-DWITH_VENDOR=OFF", "-DAPP_UI=OFF")

    # An existing consumer can pick up a regenerated dependency without regenerating its own root.
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "CMakeLists.txt").write_text(
        'cmake_minimum_required(VERSION 3.29)\nproject(legacy)\n'
        f'set(CMAKE_MODULE_PATH "{project}/cmake")\n'
        f'add_subdirectory("{repos}/example/vendor/main" vendor)\n'
        f'include("{project}/vendor/vendor_hook.cmake")\n'
        f'add_subdirectory("{project}/addon" addon)\n'
        'option(APP_UI "" ON)\n'
        f'add_subdirectory("{project}/app" app)\n',
        encoding="utf-8",
    )
    subprocess.run(["cmake", "-S", legacy, "-B", legacy / "build"], check=True)
    subprocess.run(["cmake", "--build", legacy / "build", "--target", "app"], check=True)


def test_disabled_binary_and_staging_are_conditionally_declared(tmp_path: Path) -> None:
    project = tmp_path / "project"
    write(project / "yae_project.json", {
        "name": "demo", "cpp": {"standard": "23"}, "build_options": {"WITH_SDK": False},
    })
    write(project / "yae-support.package.json", {})
    write(project / "sdk/sdk.module.json", {
        "ModuleType": "Binary", "BuildOption": "WITH_SDK",
        "Artifacts": {"unavailable": {"Url": "unused", "Sha256": "unused"}},
    })
    write(project / "addon/addon.module.json", {
        "ModuleType": "Library", "BuildOption": "WITH_SDK", "CopyDirectoriesAfterBuild": ["content"],
    })
    (project / "addon/content").mkdir()
    generate_project_files(project, tmp_path / "repos")
    root = (project / "CMakeLists.txt").read_text(encoding="utf-8")
    blocks = [part.split("endif()", 1)[0] for part in root.split("if(WITH_SDK)")[1:]]
    assert any("find_package(sdk CONFIG REQUIRED" in block for block in blocks)
    assert any("content/addon_copy_files.manifest" in block and "addon/content" in block for block in blocks)


def test_checkout_cannot_depend_on_discovery_order(tmp_path: Path) -> None:
    project = tmp_path / "project"
    write(project / "yae_project.json", {"name": "demo", "cpp": {"standard": "20"}})
    write(project / "yae-support.package.json", {})
    module = {"ModuleType": "GitClone", "GitUrl": "https://github.com/example/vendor", "GitTag": "main"}
    write(project / "a.module.json", {**module, "BuildOption": "WITH_VENDOR"})
    write(project / "b.module.json", module)
    with pytest.raises(ModuleGraphError, match="Conflicting BuildOption"):
        generate_project_files(project, tmp_path / "repos")
