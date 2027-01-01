from __future__ import annotations

from collections.abc import Callable
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from yae.github_link import GitHubLink
from yae.lockfile import LOCK
from yae.workspace import MARKER


def prepare_support_checkout(root: Path, project: Path, env: dict[str, str]) -> None:
    """Make local support edits available to the real Git fetch and lock operations."""
    if "YAE_SUPPORT_ROOT" not in env:
        return
    source = Path(env["YAE_SUPPORT_ROOT"]).resolve()
    if not (source / "yae-support.package.json").is_file():
        raise RuntimeError(f"YAE_SUPPORT_ROOT is not a yae-support checkout: {source}")

    config = json.loads((project / "yae_project.json").read_text())
    link = GitHubLink.parse(config["yae_support"]["link"])
    snapshot = root / "support"
    shutil.copytree(source, snapshot, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"))

    # An inherited index or worktree must never redirect fixture writes to the caller's repository.
    git_env = {name: value for name, value in env.items() if not name.startswith("GIT_")}

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=snapshot, env=git_env, check=True)

    git("init", "-q", "-b", link.tag)
    git("add", ".")
    git("-c", "user.name=YAE", "-c", "user.email=self-test@example.invalid", "commit", "-q", "--no-gpg-sign", "-m", "Fixture")

    index = int(env.get("GIT_CONFIG_COUNT", "0"))
    env[f"GIT_CONFIG_KEY_{index}"] = f"url.{snapshot.as_uri()}.insteadOf"
    env[f"GIT_CONFIG_VALUE_{index}"] = link.url
    env["GIT_CONFIG_COUNT"] = str(index + 1)


def run_self_test(yae_root: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="yae-self-test-") as temp_dir:
        root = Path(temp_dir).resolve()
        workspace = root / "ws"
        project = workspace / "project"
        shutil.copytree(yae_root / "tests/fixtures/minimal_project", project)
        env = dict(os.environ, YAE_DATA_DIR=str(root / "data"), PYTHONPATH=str(yae_root / "src"))
        prepare_support_checkout(root, project, env)

        def yae(*args: str, cwd: Path = project, error: str | None = None) -> str:
            result = subprocess.run(
                [sys.executable, "-m", "yae", *args], cwd=cwd, env=env, text=True, capture_output=True
            )
            if error is None:
                if result.returncode == 0:
                    return result.stdout
            elif result.returncode and error in " ".join(result.stderr.split()):
                return result.stderr
            raise RuntimeError(
                f"yae {' '.join(args)} returned {result.returncode}, expected {error or 'success'}:\n"
                f"{result.stdout}{result.stderr}"
            )

        yae("list", "--plain", error="No YAE workspace")
        yae("workspace", "create", str(workspace), "--project_dir", str(project), cwd=root)
        config = json.loads((workspace / MARKER).read_text())
        if config["version"] != 1 or config["projects"] != ["project"] or "active_project" in config:
            raise RuntimeError(f"Unexpected workspace configuration: {config}")

        yae("build", "--locked", error="Run yae lock")
        yae("lock")
        lock = (project / LOCK).read_bytes()
        output = yae("list", "--locked", "--plain", cwd=workspace)
        if output.splitlines() != [f"Project: {project}", f"{'self_test_app':30} exe", f"{'self_test_lib':30} lib"]:
            raise RuntimeError(f"Unexpected default list output:\n{output}")

        yae("configure", "--locked")
        database = workspace / "build/compile_commands.json"
        if not database.is_file() or not (workspace / database.name).samefile(database):
            raise RuntimeError(f"Expected the workspace compilation database to point to {database}")
        yae("build", "--locked", cwd=workspace)
        content_file = workspace / "build/bin/content/self_test.txt"
        if content_file.read_text().strip() != "content copied":
            raise RuntimeError(f"Expected copied content at {content_file}")

        run_content_staging_tests(lambda: yae("build", "--frozen"), project, content_file)
        yae("run", "--frozen", "--project_dir", str(project), cwd=root)
        yae("run", "--locked", "self_test_lib", error="is not an executable module")
        if (project / LOCK).read_bytes() != lock:
            raise RuntimeError("A locked command changed the lockfile")

        manifest = project / "src/self_test_lib/self_test_lib.module.json"
        data = json.loads(manifest.read_text())
        kind = data.pop("ModuleType")
        data["Targets"] = {
            "self_test_lib": {"ModuleType": kind, "BuildOption": "PRIMARY"},
            "alternate": {"ModuleType": kind},
        }
        manifest.write_text(json.dumps(data))
        content_file.unlink()
        yae("configure", "--frozen", "--", "-DPRIMARY=OFF")
        yae("build", "--frozen", "alternate")
        if content_file.read_text().strip() != "content edited":
            raise RuntimeError("The alternate target did not stage the shared content")
        info = json.loads(yae("metadata", "--frozen"))["modules"]
        if info["alternate"]["manifest"] != str(manifest) or "alternate" not in yae("list", "--plain", "--details"):
            raise RuntimeError("Missing alternate target metadata")
        yae("configure", "--frozen", "--", "-DPRIMARY=ON")
        yae("build", "--frozen", "self_test_app", "alternate")

        # A second independent project shares support and the same build tree.
        second = workspace / "second"
        source = second / "src/second_app/code/private"
        source.mkdir(parents=True)
        other = json.loads((project / "yae_project.json").read_text())
        other["name"] = "Second"
        other["default_configuration"].update(build_targets=["second_app"], run_target="second_app")
        (second / "yae_project.json").write_text(json.dumps(other))
        (second / "second.package.json").write_text('{"modules_dir":"src"}')
        (second / "src/second_app/second_app.module.json").write_text('{"ModuleType":"Executable"}')
        (source / "main.cpp").write_text("int main() { return 0; }\n")
        yae("workspace", "add", str(second))
        yae("lock", "-p", "second")
        yae("build", "--frozen")
        for name in ("second_app", "self_test_app"):
            if not (workspace / "build/bin" / name).is_file():
                raise RuntimeError(f"Missing shared executable {name}")
        if (second / "build").exists() or (project / "build").exists():
            raise RuntimeError("A member has a private build directory")
        yae("run", "--frozen", "second_app")
        yae("run", "--frozen", cwd=second)
        yae("run", "--frozen", cwd=workspace, error="Select a workspace member")
        yae("run", "--frozen", "self_test_app")
        if not (workspace / database.name).samefile(database):
            raise RuntimeError("Running another member lost the workspace database")
        (second / "local-config.json").write_text('{"run_target":"self_test_app"}')
        yae("run", "--frozen", cwd=second, error="is not an executable module")
        (second / "local-config.json").write_text('{"cmake_definitions":{"CMAKE_BUILD_TYPE":"Debug"}}')
        yae("configure", "--frozen", error="Incompatible cmake_definitions.CMAKE_BUILD_TYPE")


def run_content_staging_tests(rebuild: Callable[[], str], project_dir: Path, content_file: Path) -> None:
    """Content declared by CopyDirectoriesAfterBuild is staged into the output directory,
    which mirrors the sources: a rebuild only touches what changed, a file added later
    needs no manual configure, and a deleted one takes its staged copy with it."""

    content_dir = project_dir / "src" / "self_test_lib" / "content"
    source_file = content_dir / "self_test.txt"

    # Nothing changed, so the staged file must be left exactly as it was. Copying the
    # whole directory every build would rewrite it and move its timestamp.
    stamp_before = content_file.stat().st_mtime_ns
    rebuild()
    if content_file.stat().st_mtime_ns != stamp_before:
        raise RuntimeError(f"Expected a rebuild to leave the unchanged {content_file.name} alone")

    # An edited file must reach the output directory.
    source_file.write_text("content edited\n", encoding="utf-8")
    rebuild()
    if content_file.read_text(encoding="utf-8").strip() != "content edited":
        raise RuntimeError(f"Expected the edited content to be staged at {content_file}")

    # A file that did not exist when the project was configured must be staged too: the
    # sources are searched during the build, so this needs no configure step.
    added_file = content_dir / "added_later.txt"
    added_file.write_text("added later\n", encoding="utf-8")
    rebuild()
    staged_added_file = content_file.parent / "added_later.txt"
    if not staged_added_file.is_file():
        raise RuntimeError(f"Expected a file added after configure to be staged at {staged_added_file}")
    if staged_added_file.read_text(encoding="utf-8").strip() != "added later":
        raise RuntimeError(f"Expected the added file's content at {staged_added_file}")

    # A deleted source must take its staged copy with it, or whatever runs from the
    # output directory would still find an asset the project no longer has.
    added_file.unlink()
    rebuild()
    if staged_added_file.exists():
        raise RuntimeError(f"Expected the staged copy of a deleted source to be removed: {staged_added_file}")

    # Removing it must not disturb the files that are still staged.
    if content_file.read_text(encoding="utf-8").strip() != "content edited":
        raise RuntimeError(f"Expected {content_file} to survive the removal of an unrelated file")

    # A module stages what it staged itself, so anything else in the output directory is
    # not its to remove.
    left_by_hand = content_file.parent / "left_by_hand.txt"
    left_by_hand.write_text("left by hand\n", encoding="utf-8")
    rebuild()
    if not left_by_hand.is_file():
        raise RuntimeError(f"Expected a file the build never staged to be left alone: {left_by_hand}")
