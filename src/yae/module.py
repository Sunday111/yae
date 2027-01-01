from __future__ import annotations

from typing import Iterable, Generator
from dataclasses import dataclass
import enum
import json as json_parser
import re
from pathlib import Path

from yae import json_utils
from yae import yae_constants
from yae.errors import ModuleGraphError
from yae.github_link import parse_repo_path_from_url
from yae.github_link import versioned_repo_path

CPP_SUFFIXES = [".cpp"]
HPP_SUFFIXES = [".hpp"]
CUDA_SUFFIXES = [".cu"]


def build_option_name(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ModuleGraphError(f"Expected a build option identifier, got {value!r}")
    if value.upper() in {"ON", "OFF", "TRUE", "FALSE", "YES", "NO", "Y", "N", "IGNORE", "NOTFOUND"}:
        raise ModuleGraphError(f"Build option {value!r} is a CMake boolean constant")
    return value


@dataclass(frozen=True)
class BinaryArtifact:
    """A prebuilt archive for one system triple, pinned by URL and checksum."""

    url: str
    sha256: str


class ModuleType(enum.Enum):
    """The type of module"""

    LIBRARY = 1
    EXECUTABLE = 2
    GITCLONE = 3
    # A prebuilt binary dependency: yae downloads and unpacks a released archive
    # for the host triple instead of cloning and building source, then exposes the
    # archive's own CMake package. See BINARY handling in the resolver and emitter.
    BINARY = 4
    SHAREDLIBRARY = 5


class Module:
    """One build target and the source manifest that owns it."""

    @classmethod
    def from_manifest(cls, path: Path) -> list[Module]:
        def unique(items: list[tuple[str, object]]) -> dict:
            result = {}
            for key, value in items:
                if key in result:
                    raise ModuleGraphError(f"{path}: duplicate key {key!r}")
                result[key] = value
            return result

        data = json_parser.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
        if not isinstance(data, dict):
            raise ModuleGraphError(f"{path}: expected a module object")
        if "Targets" not in data:
            return [cls(path, data)]

        targets = data.pop("Targets")
        stem = path.name.removesuffix(yae_constants.MODULE_EXT)
        if not isinstance(targets, dict) or stem not in targets:
            raise ModuleGraphError(f"{path}: Targets must contain {stem!r}")
        settings = {"Dependencies", "EnableLTO", "CompressDebugInfo", "EnableTesting", "BuildOption", "CppRuntime"}
        common = settings | {"ExtraCMakeFiles", "CopyDirectoriesAfterBuild", "CMakeOptions"}
        if unknown := data.keys() - common:
            raise ModuleGraphError(f"{path}: invalid fields with Targets: {sorted(unknown)}")

        modules = []
        for name, target in targets.items():
            if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*", name):
                raise ModuleGraphError(f"{path}: invalid target name {name!r}")
            if not isinstance(target, dict) or target.get("ModuleType") not in ("Library", "SharedLibrary", "Executable"):
                raise ModuleGraphError(f"{path}: {name} must be a Library, SharedLibrary or Executable")
            if unknown := target.keys() - settings - {"ModuleType"}:
                raise ModuleGraphError(f"{path}: invalid fields for {name}: {sorted(unknown)}")
            deps = {"Public": [], "Private": []}
            for config in (data, target):
                groups = config.get("Dependencies", {})
                if not isinstance(groups, dict) or groups.keys() - deps.keys():
                    raise ModuleGraphError(f"{path}: invalid Dependencies for {name}")
                for scope, entries in groups.items():
                    if not isinstance(entries, list) or not all(isinstance(x, str) for x in entries):
                        raise ModuleGraphError(f"{path}: invalid {scope} dependencies for {name}")
                    deps[scope] = list(dict.fromkeys(deps[scope] + entries))
            if conflicts := set(deps["Public"]).intersection(deps["Private"]):
                raise ModuleGraphError(f"{path}: conflicting visibility for {name}: {sorted(conflicts)}")
            modules.append(cls(path, {**data, **target, "Dependencies": deps}, name))

        for module in modules:
            module.variants = modules
        return modules

    @property
    def export_prefix(self) -> str:
        return re.sub(r"[^A-Z0-9_]|^(?=[0-9])", "_", self.name.upper())

    @property
    def directory_option(self) -> str | None:
        options = {m.build_option for m in self.variants}
        return None if None in options else " OR ".join(sorted(option for option in options if option is not None))

    def __init__(self, file_path: Path, data: dict | None = None, target: str | None = None):
        self.__module_file_path = file_path
        self.__module_root_dir = self.__module_file_path.parent.resolve()
        self.manifest_name = file_path.name.removesuffix(yae_constants.MODULE_EXT)
        self.__module_name = target or self.manifest_name
        self.multi_target = target is not None
        self.variants: list[Module] = [self]
        self.__private_modules: list[str] = list()
        self.__public_modules: list[str] = list()
        self.__module_type = ModuleType.LIBRARY
        json = data if data is not None else json_utils.read_json_file(file_path)
        if "Targets" in json:
            raise ModuleGraphError(f"{file_path}: use Module.from_manifest to read multiple targets")
        self.build_option = build_option_name(json["BuildOption"]) if "BuildOption" in json else None
        self.__read_module_type(json)
        if "CppRuntime" in json and (
            self.module_type not in (ModuleType.EXECUTABLE, ModuleType.SHAREDLIBRARY)
            or json["CppRuntime"] != "Shared"
        ):
            raise ModuleGraphError(f"{file_path}: CppRuntime must be Shared on an executable or shared library")
        self.shared_cpp_runtime = "CppRuntime" in json
        self.__read_dependencies(json)
        if self.module_type == ModuleType.GITCLONE:
            self.__git_url = json["GitUrl"]
            self.__git_tag = json["GitTag"]
        if self.module_type == ModuleType.BINARY:
            self.__read_binary(json)
        self.__cmake_file_path = json.get("CMakeFilePath", "")

        self.__cmake_target_name: None | str = json.get("TargetName", None)
        if self.module_type == ModuleType.SHAREDLIBRARY and self.cmake_target_name != self.name:
            raise ModuleGraphError(f"{file_path}: SharedLibrary uses its manifest target name, omit TargetName")
        self.__enable_testing: bool = json.get("EnableTesting", False)
        self.__cmake_options = self.__read_cmake_options(json)
        self.__cmake_modular_targets = json.get("CMakeModularTargets", list())
        self.__cmake_exclude_from_all = json.get("CMakeExcludeFromAll", False)
        self.__cmake_add_subdirectory = json.get("CMakeAddSubdirectory", True)
        self.__generate_cmake_file = json.get("GenerateCMakeFile", True)
        self.__enable_lto: bool | None = json.get("EnableLTO", None)
        self.__compress_debug_info: bool = json.get("CompressDebugInfo", True)
        self.__extra_cmake_files: list[str] = json.get("ExtraCMakeFiles", [])

        if self.module_type == ModuleType.GITCLONE:
            self.__local_path = self.__read_clone_local_path(json)

        self.__post_build_copy_dirs: list[Path] = [
            self.root_dir / x for x in json.get("CopyDirectoriesAfterBuild", list())
        ]

    def __read_dependencies(self, file_data: dict):
        key_dependencies = "Dependencies"
        key_public = "Public"
        key_private = "Private"
        dependencies: dict = file_data.get(key_dependencies, {})
        self.__private_modules = dependencies.get(key_private, [])
        self.__public_modules = dependencies.get(key_public, [])

    def __read_module_type(self, file_data: dict):
        key_module_type = "ModuleType"
        module_type_str: str = file_data[key_module_type]
        self.__module_type = ModuleType[module_type_str.upper()]

    def __read_clone_local_path(self, file_data: dict) -> Path:
        repo_path = parse_repo_path_from_url(self.git_url)
        if repo_path is not None:
            return versioned_repo_path(repo_path, self.git_tag)
        local_path = Path(file_data["LocalPath"])
        if local_path.is_absolute() or not local_path.parts or ".." in local_path.parts:
            raise ModuleGraphError(f"GitClone module '{self.name}' LocalPath must stay within the repositories root")
        return local_path

    def __read_binary(self, file_data: dict) -> None:
        # Triple -> {"Url": ..., "Sha256": ...}. The set of triples is the set of
        # systems this dependency ships prebuilt for; the checksum is mandatory
        # because a downloaded blob has no other integrity guarantee.
        self.__artifacts: dict[str, BinaryArtifact] = {}
        for triple, spec in file_data["Artifacts"].items():
            self.__artifacts[triple] = BinaryArtifact(url=spec["Url"], sha256=spec["Sha256"])
        if not self.__artifacts:
            raise ModuleGraphError(f"Binary module '{self.name}' declares no artifacts")
        # find_package name defaults to the module name; the archive's config
        # package and the target it exports (via CMakeModularTargets) are what
        # consumers actually link.
        self.__find_package_name: str = file_data.get("FindPackage", self.name)

    def __read_cmake_options(self, file_data: dict) -> dict[str, bool]:
        options = file_data.get("CMakeOptions", {})
        if not isinstance(options, dict):
            raise ModuleGraphError(f"Module '{self.name}' CMakeOptions must be an object")
        for name, value in options.items():
            if not isinstance(value, bool):
                raise ModuleGraphError(f"Module '{self.name}' CMake option '{name}' must be boolean")
        return options

    def select_artifact(self, triple: str) -> BinaryArtifact:
        artifact = self.__artifacts.get(triple)
        if artifact is None:
            available = ", ".join(sorted(self.__artifacts)) or "none"
            raise ModuleGraphError(
                f"Binary module '{self.name}' has no artifact for system triple '{triple}' (available: {available})"
            )
        return artifact

    def binary_extract_dir(self, triple: str) -> Path:
        """Where the artifact for `triple` is unpacked - beside the manifest, git-ignored."""
        return self.root_dir / ".prebuilt" / triple

    @property
    def artifacts(self) -> dict[str, BinaryArtifact]:
        return self.__artifacts

    @property
    def find_package_name(self) -> str:
        return self.__find_package_name

    @property
    def cmake_file_path(self) -> str:
        return self.__cmake_file_path

    @property
    def post_build_copy_dirs(self) -> Generator[Path, None, None]:
        yield from self.__post_build_copy_dirs

    @property
    def git_url(self) -> str:
        return self.__git_url

    @property
    def git_tag(self) -> str:
        return self.__git_tag

    @property
    def root_dir(self) -> Path:
        """Root directory of module"""
        return self.__module_root_dir

    @property
    def name(self) -> str:
        """Module name"""
        return self.__module_name

    @property
    def module_file_path(self) -> Path:
        """Path to module.json file"""
        return self.__module_file_path

    @property
    def public_dependencies(self) -> list[str]:
        """Returns list of public dependencies for this modules"""
        return self.__public_modules

    @property
    def private_dependencies(self) -> list[str]:
        """Returns list of private dependencies for this modules"""
        return self.__private_modules

    @property
    def all_dependencies(self) -> Generator[str, None, None]:
        """Yields all dependencies for this module"""
        yield from self.public_dependencies
        yield from self.private_dependencies

    @property
    def module_type(self) -> ModuleType:
        """Returns the type of module"""
        return self.__module_type

    @property
    def extra_cmake_files(self) -> Generator[str, None, None]:
        yield from self.__extra_cmake_files

    @property
    def source_files(self) -> Iterable[Path]:
        """Yields all source files for module"""

        def suffixes() -> Iterable[str]:
            yield from CPP_SUFFIXES
            yield from HPP_SUFFIXES
            yield from CUDA_SUFFIXES

        for suffix in suffixes():
            yield from self.root_dir.rglob(f"*{suffix}")

    @property
    def should_add_subdirectory(self) -> bool:
        return self.__cmake_add_subdirectory

    @property
    def generate_cmake_file(self) -> bool:
        return self.__generate_cmake_file

    @property
    def cmake_target_name(self) -> str:
        if self.__cmake_target_name is None:
            return self.name
        return self.__cmake_target_name

    @property
    def cmake_exclude_from_all(self) -> bool:
        return self.__cmake_exclude_from_all

    @property
    def cmake_modular_targets(self) -> list[str]:
        return self.__cmake_modular_targets

    @property
    def enable_testing(self) -> bool:
        return self.__enable_testing

    @property
    def cmake_options(self) -> dict[str, bool]:
        return self.__cmake_options

    @property
    def local_path(self) -> Path:
        return self.__local_path

    @property
    def enable_lto(self) -> bool | None:
        return self.__enable_lto

    @property
    def specifies_lto(self) -> bool:
        return not (self.enable_lto is None)

    @property
    def compress_debug_info(self) -> bool:
        return self.__compress_debug_info

    @classmethod
    def glob_files_in(cls, root: Path) -> Iterable[Path]:
        return root.rglob(f"*{yae_constants.MODULE_EXT}")

    @classmethod
    def glob_in(cls, root: Path) -> Generator[Module, None, None]:
        for path in cls.glob_files_in(root):
            yield from cls.from_manifest(path)

    @classmethod
    def sorted_glob_in(cls, root: Path) -> list[Module]:
        return sorted(cls.glob_in(root), key=lambda x: x.name)
