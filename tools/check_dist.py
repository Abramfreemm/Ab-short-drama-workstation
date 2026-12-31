"""Verify a clean pair of release archives before making their checksums public."""

from __future__ import annotations

import os
import tarfile
import tomllib
import zipfile
from email.parser import BytesParser
from hashlib import sha256
from pathlib import Path, PurePosixPath

from jiang_theatre import __version__

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(message)


def check_paths(names: list[str]) -> None:
    require(len(names) == len(set(names)), "Duplicate archive members")
    for name in names:
        path = PurePosixPath(name)
        require(
            not path.is_absolute()
            and ".." not in path.parts
            and not any(part.startswith(".") and part != ".gitignore" for part in path.parts)
            and not {"artifacts", "output", "private-corpus", "__pycache__"}.intersection(
                path.parts
            )
            and not any(char in name for char in "\\:")
            and not name.endswith((".pem", ".key", ".local.json", ".pyc")),
            f"Unsafe release path: {name}",
        )


def main() -> None:
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = meta["version"]
    require(__version__ == version, "Python and project versions differ")
    if os.getenv("GITHUB_REF_TYPE") == "tag":
        require(os.environ["GITHUB_REF_NAME"] == f"v{version}", "Tag and package versions differ")
    stem = f"jiang_theatre-{version}"
    wheel = DIST / f"{stem}-py3-none-any.whl"
    source = DIST / f"{stem}.tar.gz"
    require(
        {p.name for p in DIST.iterdir()} - {"SHA256SUMS"} == {wheel.name, source.name},
        "Expected one clean build in dist/",
    )
    license_text = (ROOT / "LICENSE").read_bytes().replace(b"\r\n", b"\n")
    with tarfile.open(source, "r:gz") as archive, zipfile.ZipFile(wheel) as built:
        check_paths(archive.getnames())
        check_paths(built.namelist())
        require(
            all(m.isfile() and m.name.startswith(f"{stem}/") for m in archive),
            "Unexpected source entry",
        )
        members = {n.removeprefix(stem + "/") for n in archive.getnames()}
        require(
            {
                "LICENSE",
                "README.md",
                "docs/letter.svg",
                "docs/ACTING.md",
                "docs/SOUND.md",
                "docs/STYLE.md",
                "docs/SERVICE.md",
                "docs/DATABASE.md",
                "docs/SQLITE_WORKBENCH.md",
                "docs/READ_VIEWS.md",
                "docs/OFFLINE_TASKS.md",
                "docs/LOCAL_API.md",
                "docs/MCP.md",
                "docs/AGENT_BRIDGE.md",
                "docs/WORKBENCH_UI.md",
                "docs/AGENT_PANEL.md",
                "docs/EXTERNAL_GENERATION.md",
                "docs/style-palette.svg",
                "tests/fixtures/visual.md",
                "tests/fixtures/grading.md",
                "tests/fixtures/acting.md",
                "tests/fixtures/sound.md",
            }
            <= members,
            "Missing documentation or license",
        )
        require(
            {f"schemas/{p.name}" for p in (ROOT / "schemas").glob("*.schema.json")}
            == {n for n in members if n.startswith("schemas/")},
            "Schema inventory differs",
        )
        info = f"{stem}.dist-info/"
        require(built.testzip() is None, "Wheel CRC error")
        package = {n for n in built.namelist() if not n.startswith(info)}
        require(
            package == {n.removeprefix("src/") for n in members if n.startswith("src/")},
            "Wheel and sdist package files differ",
        )
        require(
            all(
                n.startswith("jiang_theatre/")
                and (n.endswith((".py", "py.typed")) or n.startswith("jiang_theatre/workbench_ui/"))
                for n in package
            ),
            "Unexpected wheel payload",
        )
        metadata = BytesParser().parsebytes(built.read(info + "METADATA"))
        require(
            metadata["Version"] == version and metadata["License-Expression"] == "MIT",
            "Unexpected wheel metadata",
        )
        require(
            built.read(info + "licenses/LICENSE").replace(b"\r\n", b"\n") == license_text,
            "Wheel license differs",
        )
    sums = "".join(f"{sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in (wheel, source))
    (DIST / "SHA256SUMS").write_text(sums, encoding="ascii", newline="\n")
    print(sums, end="")


if __name__ == "__main__":
    main()
