import json
from pathlib import Path
import subprocess

import pytest

from yae.cmake_project import generate_project_files
from yae.errors import ModuleGraphError
from yae.module import Module
from yae.module_registry import ModuleRegistry


def write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


@pytest.mark.parametrize("data", [
    {"Targets": {}},
    {"Targets": {"other": {"ModuleType": "Library"}}},
    {"Targets": {"lib": {"ModuleType": "GitClone"}}},
    {"Targets": {"lib": {"ModuleType": "Library"}}, "ModuleType": "Library"},
    {"Targets": {"bad name": {}, "lib": {"ModuleType": "Library"}}},
    {"Targets": {"lib": {"ModuleType": "Library", "Dependencies": {"Private": ["other"]}}},
     "Dependencies": {"Public": ["other"]}},
])
def test_invalid_manifest(tmp_path, data):
    file = tmp_path / "lib.module.json"
    write(file, data)
    with pytest.raises(ModuleGraphError):
        Module.from_manifest(file)


def test_variant_graph(tmp_path):
    file = tmp_path / "lib.module.json"
    file.write_text('{"Targets":{"lib":{"ModuleType":"Library"},"lib":{"ModuleType":"Library"}}}')
    with pytest.raises(ModuleGraphError, match="duplicate"):
        Module.from_manifest(file)
    write(file, {"Targets": {
        "lib": {"ModuleType": "Library", "Dependencies": {"Private": ["alt"]}},
        "alt": {"ModuleType": "Library", "Dependencies": {"Public": ["lib"]}},
    }})
    registry = ModuleRegistry()
    assert registry.add(Module.glob_in(tmp_path))
    assert registry.ensure_single_module_rules()
    assert not registry.ensure_dependency_graph_is_valid()
    write(tmp_path / "other/alt.module.json", {"ModuleType": "Library"})
    assert not ModuleRegistry().add(Module.glob_in(tmp_path))


def test_build_variants(tmp_path):
    root = tmp_path / "project"
    build = tmp_path / "build"
    write(root / "yae_project.json", {"name": "sample", "cpp": {"standard": "20"}})
    write(root / "yae-support.package.json", {})
    (root / "cmake").mkdir()
    (root / "cmake/set_compiler_options.cmake").write_text(
        "function(set_generic_compiler_options target access)\nendfunction()\n"
    )
    (root / "scripts").mkdir()
    (root / "scripts/stage_directories.py").write_text(
        "import sys\nif '--source' in sys.argv:\n    open('staged', 'a').write('x')\n"
    )
    for dep in ("common", "extra"):
        write(root / dep / f"{dep}.module.json", {"ModuleType": "Library"})
        (root / dep / f"{dep}.hpp").touch()
    lib = root / "lib"
    write(lib / "lib.module.json", {
        "Dependencies": {"Public": ["common"]},
        "Targets": {
            "lib": {"ModuleType": "Library", "BuildOption": "PRIMARY"},
            "alt": {"ModuleType": "Library", "BuildOption": "SECONDARY",
                    "Dependencies": {"Public": ["common"], "Private": ["extra"]}},
        },
        "ExtraCMakeFiles": ["variants"], "CopyDirectoriesAfterBuild": ["content"],
    })
    (lib / "content").mkdir()
    (lib / "variants.cmake").write_text("""
if(TARGET alt)
    get_target_property(deps alt YAE_PUBLIC_DEPENDENCIES)
    get_target_property(extra alt YAE_PRIVATE_DEPENDENCIES)
    if(NOT deps STREQUAL "common" OR NOT extra STREQUAL "extra")
        message(FATAL_ERROR "Incorrect target metadata")
    endif()
    target_compile_definitions(alt PRIVATE ALT)
    file(CONFIGURE OUTPUT wrapper.cpp CONTENT "int wrapper(){return 1;}")
    target_sources(alt PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/wrapper.cpp")
endif()
""")
    source = lib / "shared.cpp"
    source.write_text("#ifdef ALT\nint wrapper(); int value(){return wrapper();}\n#else\nint value(){return 0;}\n#endif\n")
    for target in ("lib", "alt"):
        app = root / f"run_{target}"
        write(app / f"run_{target}.module.json", {"ModuleType": "Executable", "CompressDebugInfo": False,
                                                 "Dependencies": {"Private": [target]}})
        (app / "main.cpp").write_text(f"int value(); int main(){{return value() != {int(target == 'alt')};}}")
    generate_project_files(root)
    generated = (lib / "CMakeLists.txt").read_bytes()
    generate_project_files(root)
    assert generated == (lib / "CMakeLists.txt").read_bytes()

    def configure(*options):
        subprocess.run(["cmake", "-G", "Ninja", "-S", root, "-B", build, *options], check=True)

    def compile_apps(*targets):
        subprocess.run(["cmake", "--build", build, "--target", *targets], check=True)
        for target in targets:
            subprocess.run([build / "bin" / target], check=True)

    configure("-DPRIMARY=OFF")
    compile_apps("run_alt")
    assert not list(build.rglob("liblib.a"))
    configure("-DPRIMARY=ON", "-DSECONDARY=OFF")
    compile_apps("run_lib")
    configure("-DSECONDARY=ON")
    compile_apps("run_alt", "run_lib")
    assert next(build.rglob("staged")).read_text() == "xxx"
    def stamp(name):
        return next(build.rglob(f"lib{name}.a")).stat().st_mtime_ns

    before = stamp("lib"), stamp("alt")
    compile_apps("run_alt", "run_lib")
    assert before == (stamp("lib"), stamp("alt"))
    wrapper = next(build.rglob("wrapper.cpp"))
    wrapper.write_text(wrapper.read_text() + "\n")
    compile_apps("run_alt", "run_lib")
    assert stamp("lib") == before[0] and stamp("alt") > before[1]
    source.write_text(source.read_text() + "\n")
    compile_apps("run_lib")
    assert stamp("lib") > before[0]
    added = lib / "added.cpp"
    added.touch()
    compile_apps("run_alt")
    assert list(build.rglob("added.cpp.o"))
    moved = added.rename(lib / "moved.cpp")
    compile_apps("run_alt")
    assert list(build.rglob("moved.cpp.o"))
    moved.unlink()
    compile_apps("run_alt")
    assert "moved.cpp" not in (build / "build.ninja").read_text()


def test_header_and_executable_variants(tmp_path):
    root = tmp_path / "project"
    build = tmp_path / "build"
    write(root / "yae_project.json", {"name": "sample", "cpp": {"standard": "20"}})
    write(root / "yae-support.package.json", {})
    (root / "cmake").mkdir()
    (root / "cmake/set_compiler_options.cmake").write_text(
        "function(set_generic_compiler_options target access)\nendfunction()\n"
    )
    write(root / "api/api.module.json", {
        "Targets": {"api": {"ModuleType": "Library"}, "other": {"ModuleType": "Library"}},
    })
    include = root / "api/code/public"
    include.mkdir(parents=True)
    (include / "api.hpp").write_text("constexpr int result = 0;\n")
    write(root / "app/app.module.json", {
        "CompressDebugInfo": False,
        "Targets": {
            "app": {"ModuleType": "Executable", "Dependencies": {"Private": ["api"]}},
            "tool": {"ModuleType": "Executable", "Dependencies": {"Private": ["other"]}},
        },
    })
    (root / "app/main.cpp").write_text("#include <api.hpp>\nint main() { return result; }\n")
    generate_project_files(root)
    subprocess.run(["cmake", "-G", "Ninja", "-S", root, "-B", build], check=True)
    subprocess.run(["cmake", "--build", build, "--target", "tool"], check=True)
    assert not (build / "bin/app").exists()
    subprocess.run([build / "bin/tool"], check=True)


def test_hook_dependency_order_and_options(tmp_path):
    root = tmp_path / "project"
    write(root / "yae_project.json", {"name": "sample", "cpp": {"standard": "20"}})
    write(root / "yae-support.package.json", {})
    (root / "cmake").mkdir()
    (root / "cmake/set_compiler_options.cmake").write_text(
        "function(set_generic_compiler_options target access)\nendfunction()\n"
    )
    write(root / "app/app.module.json", {
        "ModuleType": "Library", "Dependencies": {"Public": ["second"]}, "ExtraCMakeFiles": ["check"],
    })
    (root / "app/check.cmake").write_text("""
if(NOT TARGET second)
    message(FATAL_ERROR "Missing sibling before consumer")
endif()
""")
    write(root / "lib/lib.module.json", {
        "Targets": {
            "lib": {"ModuleType": "Library"},
            "second": {"ModuleType": "Library", "Dependencies": {"Private": ["zdep"]}},
        },
        "ExtraCMakeFiles": ["check"],
    })
    write(root / "zdep/zdep.module.json", {"ModuleType": "Library", "BuildOption": "WITH_DEP"})
    (root / "lib/check.cmake").write_text("""
get_target_property(deps second YAE_PRIVATE_DEPENDENCIES)
if(WITH_DEP)
    if(NOT TARGET zdep OR NOT deps STREQUAL "zdep")
        message(FATAL_ERROR "Missing sibling dependency")
    endif()
elseif(NOT deps STREQUAL "")
    message(FATAL_ERROR "Disabled dependency in hook metadata")
endif()
""")
    generate_project_files(root)
    for value in ("ON", "OFF"):
        subprocess.run(["cmake", "-G", "Ninja", "-S", root, "-B", tmp_path / "build",
                        f"-DWITH_DEP={value}"], check=True)
