"""Utilities to generate cmake files"""

from __future__ import annotations

from contextlib import contextmanager
from io import StringIO
from typing import Iterable, Iterator, TextIO
from pathlib import Path
from uuid import uuid4


class CMakeGenerator:
    """Generates tokens for CMakeLists.txt"""

    def __init__(self, file: TextIO) -> None:
        self.__file = file

    @classmethod
    @contextmanager
    def output(cls, directory: Path) -> Iterator[CMakeGenerator]:
        """Publish complete CMake files, leaving identical shared modules untouched."""
        path = cls.make_file_path(directory)
        contents = StringIO()
        yield cls(contents)
        data = contents.getvalue().encode("utf-8")
        if path.is_file() and path.read_bytes() == data:
            return
        temporary = path.with_name(f".{path.name}.{uuid4().hex}")
        try:
            temporary.write_bytes(data)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    @contextmanager
    def if_enabled(self, option: str | None) -> Iterator[CMakeGenerator]:
        if option is None:
            yield self
            return
        block = StringIO()
        yield CMakeGenerator(block)
        self.line(f"if({option})")
        for line in block.getvalue().splitlines():
            if line:
                self.line(f"    {line}")
        self.line("endif()")

    def version_line(self, major: int, minor: int):
        """version line"""
        self.__write(f"cmake_minimum_required(VERSION {major}.{minor})\n")

    def project_line(self, project_name: str):
        """Project line"""
        self.__write(f"project({project_name})\n")

    def add_subdirectory(
        self,
        path: Path | str,
        is_system: bool = False,
        exclude_from_all: bool = False,
        build_directory: str | None = None,
    ):
        """add_subdirectory(path)"""
        if isinstance(path, str):
            self.__write(f"add_subdirectory({path}")
        else:
            self.__write(f"add_subdirectory({path.as_posix()}")
        if build_directory is not None:
            self.__write(f" {build_directory}")
        if is_system:
            self.__write(" SYSTEM")
        if exclude_from_all:
            self.__write(" EXCLUDE_FROM_ALL")
        self.line(")")

    @staticmethod
    def make_file_path(directory: Path) -> Path:
        """Makes cmake file path at specified directory"""
        assert directory.is_dir()
        return directory / "CMakeLists.txt"

    def make_list_variable(self, variable_name: str, values: Iterable):
        self.__write(f"set({variable_name}\n    ")
        self.__write("\n    ".join(values))
        self.line(")")

    def make_paths_list_variable(self, variable_name: str, paths: Iterable[Path]):
        self.make_list_variable(
            variable_name,
            ("${CMAKE_CURRENT_SOURCE_DIR}/" + path.as_posix() for path in paths),
        )

    def add_library(self, library_name: str, library_type: str, sources_variable_name: str):
        self.line(f"add_library({library_name} {library_type} ${{{sources_variable_name}}})")

    def add_executable(self, target_name: str, sources_variable_name: str):
        self.line(f"add_executable({target_name} ${{{sources_variable_name}}})")

    def target_link_libraries(self, target_name: str, access: str, dependencies: list[str]):
        if len(dependencies) > 0:
            declaration = f"target_link_libraries({target_name} {access} "
            self.__write(declaration)
            if len(dependencies) < 2:
                self.__write(dependencies[0])
            else:
                space = ""
                self.__write(f"\n{space:{len(declaration)}}".join(dependencies))
            self.line(")")

    def define_cpp_standard(self, standard: int):
        self.line(f"set(CMAKE_CXX_STANDARD {standard})")

    def require_cpp_standard(self):
        self.line("set(CMAKE_CXX_STANDARD_REQUIRED ON)")

    def disable_cpp_extensions(self):
        self.line("set(CMAKE_CXX_EXTENSIONS OFF)")

    def define_cuda_standard(self, standard: int):
        self.line(f"set(CMAKE_CUDA_STANDARD {standard})")

    def require_cuda_standard(self):
        self.line("set(CMAKE_CUDA_STANDARD_REQUIRED ON)")

    def disable_cuda_extensions(self):
        self.line("set(CMAKE_CUDA_EXTENSIONS OFF)")

    @staticmethod
    def patch_rel_path(rel_path: Path):
        return f"${{CMAKE_CURRENT_SOURCE_DIR}}/{rel_path.as_posix()}"

    def __write(self, text: str):
        self.__file.write(text)

    def line(self, content: str | None = None):
        if content is not None:
            self.__write(content)
        self.__write("\n")

    def include(self, cmake_module_name: str):
        self.line(f"include({cmake_module_name})")

    def target_include_directories(self, target: str, access: str, rel_dirs: Iterable[Path]):
        declaration = f"target_include_directories({target} {access} "
        self.__write(declaration)
        space = ""
        self.__write(f"\n{space:{len(declaration)}}".join(self.patch_rel_path(dir) for dir in rel_dirs))
        self.line(")")

    def option(self, name: str, value: bool) -> None:
        self.line(f"option({name} \"\" {'ON' if value else 'OFF'})")

    def header_comment(self, text: str):
        header_width = 80
        self.line(f"# { text :-^{header_width}}")
