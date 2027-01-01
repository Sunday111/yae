import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from yae.cmake_project import generate_module_files
from yae.errors import ModuleGraphError
from yae.module import Module
from yae.resolver import resolve_project
from yae.toolchain import generate_toolchain_file
from yae.workspace import Workspace
from yae.workspace_build import combine, generate_workspace


def write(path: Path, data: dict | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))


def project(root: Path) -> None:
    write(root / "yae_project.json", {"name": "sample", "cpp": {"standard": "20"}})
    write(root / "yae-support.package.json", {})
    write(root / "cmake/set_compiler_options.cmake", "function(set_generic_compiler_options target access)\nendfunction()\n")
    write(root / "helper/helper.module.json", {"ModuleType": "Library"})
    write(root / "helper/helper.cpp", """
#include <filesystem>
int value = 0;
int increment() { return std::filesystem::current_path().empty() ? -1 : ++value; }
""")
    write(root / "counter/counter.module.json", {
        "Targets": {
            "counter": {"ModuleType": "Library"},
            "counter_shared": {"ModuleType": "SharedLibrary", "BuildOption": "WITH_SHARED", "CppRuntime": "Shared"},
        },
        "Dependencies": {"Private": ["helper"]},
    })
    write(root / "counter/code/public/counter.hpp", """
#include <counter_shared/export.hpp>
#ifndef COUNTER_SHARED_NO_EXPORT
#error Missing visibility macros
#endif
extern "C" COUNTER_SHARED_API int next_value();
""")
    write(root / "counter/count.cpp", """
#include <counter.hpp>
int increment();
extern "C" int hidden() { return increment(); }
int next_value() { return hidden(); }
""")
    write(root / "bridge/bridge.module.json", {
        "ModuleType": "SharedLibrary", "BuildOption": "WITH_SHARED", "CppRuntime": "Shared",
        "Dependencies": {"Public": ["counter_shared"]}, "ExtraCMakeFiles": ["wrapper"],
    })
    write(root / "bridge/wrapper.cmake", """
file(CONFIGURE OUTPUT wrapper.cpp CONTENT [[
#include <bridge/export.hpp>
#include <counter.hpp>
extern "C" BRIDGE_API int via_bridge() { return next_value(); }
]])
target_sources(bridge PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/wrapper.cpp")
""")
    write(root / "app/app.module.json", {
        "ModuleType": "Executable", "BuildOption": "WITH_SHARED", "CompressDebugInfo": False,
        "Dependencies": {"Private": ["bridge"]}, "CppRuntime": "Shared",
    })
    write(root / "app/main.cpp", """
#include <counter.hpp>
#include <bridge/export.hpp>
#include <iostream>
#if defined(counter_shared_EXPORTS) || defined(bridge_EXPORTS) || defined(COUNTER_SHARED_STATIC)
#error Leaked producer or static definitions
#endif
extern "C" BRIDGE_API int via_bridge();
int main() { std::cout << next_value() << via_bridge(); }
""")
    write(root / "local/local.module.json", {
        "ModuleType": "Executable", "CompressDebugInfo": False, "Dependencies": {"Private": ["counter"]},
    })
    write(root / "local/main.cpp", """
#include <counter.hpp>
#include <iostream>
#ifndef COUNTER_SHARED_STATIC
#error Missing static definition
#endif
int main() { std::cout << next_value(); }
""")


@pytest.mark.skipif(sys.platform != "linux", reason="Inspects ELF dynamic symbols")
@pytest.mark.parametrize("compiler,cpplib", [("gcc", None), ("clang", "gcc-static"), ("clang", "llvm-static")])
def test_shared_and_static(tmp_path, compiler, cpplib):
    if not shutil.which(compiler):
        pytest.skip(f"{compiler} unavailable")
    if cpplib == "llvm-static":
        for lib in ("libc++.a", "libc++abi.a", "libc++.so"):
            if not Path(subprocess.check_output(["clang++", f"--print-file-name={lib}"], text=True).strip()).is_file():
                pytest.skip(f"{lib} unavailable")
    project(tmp_path / "sample")
    graph = combine([resolve_project(tmp_path / "sample")])
    generate_module_files(graph)
    generate_workspace(Workspace(tmp_path, {"projects": ["sample"]}), graph)
    toolchain = generate_toolchain_file({"compiler": compiler, "linker": "ld", "cpplib": cpplib}, tmp_path)
    for enabled in ("OFF", "ON"):
        build = tmp_path / enabled
        subprocess.run(["cmake", "-S", tmp_path / ".yae", "-B", build, "-G", "Ninja",
                        f"-DCMAKE_TOOLCHAIN_FILE={toolchain}", f"-DWITH_SHARED={enabled}",
                        "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"], check=True)
        subprocess.run(["cmake", "--build", build, "--target", "local"], check=True)
        assert not list((build / "lib").glob("*.so"))
        assert subprocess.check_output([build / "bin/local"], cwd=tmp_path) == b"1"
    subprocess.run(["cmake", "--build", build, "--target", "app"], check=True)
    exports = subprocess.check_output(["nm", "-D", "--defined-only", build / "lib/libcounter_shared.so"], text=True)
    assert " next_value" in exports and " hidden" not in exports
    assert "increment" not in exports and " value" not in exports
    if cpplib:
        runtime = "libc++.so" if cpplib == "llvm-static" else "libstdc++.so"
        for binary in ("bin/app", "lib/libcounter_shared.so", "bin/local"):
            dynamic = subprocess.check_output(["readelf", "-d", build / binary], text=True)
            assert (runtime in dynamic) == (binary != "bin/local")
    relocated = tmp_path / "relocated"
    build.rename(relocated)
    assert subprocess.check_output([relocated / "bin/app"], cwd=tmp_path) == b"12"


@pytest.mark.parametrize("kind,runtime", [("Library", "Shared"), ("Executable", "unknown"), ("SharedLibrary", False)])
def test_invalid_runtime(tmp_path, kind, runtime):
    path = tmp_path / "sample.module.json"
    write(path, {"ModuleType": kind, "CppRuntime": runtime})
    with pytest.raises(ModuleGraphError, match="CppRuntime"):
        Module.from_manifest(path)


def test_shared_target_name(tmp_path):
    path = tmp_path / "counter.module.json"
    write(path, {"ModuleType": "SharedLibrary", "TargetName": "other"})
    with pytest.raises(ModuleGraphError, match="TargetName"):
        Module.from_manifest(path)
