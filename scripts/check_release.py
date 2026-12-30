"""Inspect built distributions without installing them or extracting them to disk."""

import json
import re
import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

# Deliberately narrow. Keep local settings and run data out of both distributions.
CODE = re.compile(r"vacagent/(?:engine/)?[a-z_]+\.py")
WHEEL_INFO = re.compile(
    r"vacagent-[^/]+\.dist-info/(?:METADATA|WHEEL|RECORD|entry_points\.txt|top_level\.txt)"
)
SOURCE = re.compile(
    r"(?:tests/[a-z_]+\.py|scripts/check_release\.py|docs/guide\.fr\.md|"
    r"vacagent\.egg-info/(?:PKG-INFO|SOURCES\.txt|[a-z_]+\.txt))"
)
SOURCE_FILES = {
    ".env.example",
    "conf.example.json",
    "CONTRIBUTING.md",
    "MANIFEST.in",
    "PKG-INFO",
    "README.md",
    "SECURITY.md",
    "pyproject.toml",
    "setup.cfg",
}
PRIVATE = re.compile(
    rb"/(?:[U]sers|[h]ome)/[^/\s]+/|[A-Za-z]:[\\/][Uu]sers[\\/]"
    rb"|-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    rb"|(?:gh[pousr]_|github_pat_|sk-)[a-zA-Z0-9_-]{20,}"
    rb"|(?m:^[ \t]*LM_STUDIO_API_KEY[ \t]*=[ \t]*\S+)"
)


def check_content(path: str, data: bytes):
    if PRIVATE.search(data):
        raise SystemExit(f"Possible private path or credential in {path}")
    if path == "conf.example.json" and json.loads(data) != {}:
        raise SystemExit("The public directory map must be empty")
    if path == ".env.example":
        settings = dict(
            line.split("=", 1) for line in data.decode().splitlines() if line.startswith("LM_")
        )
        for name in ("LM_STUDIO_MODEL", "LM_STUDIO_VISION_MODEL", "LM_STUDIO_API_KEY"):
            if settings.get(name) != "":
                raise SystemExit(f"Expected an empty {name} in the example")


def check_wheel(path: Path):
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not (CODE.fullmatch(name) or WHEEL_INFO.fullmatch(name)):
                raise SystemExit(f"Unexpected wheel member: {name}")
            check_content(name, archive.read(name))
        if "vacagent/cli.py" not in archive.namelist() or not any(
            name.endswith(".dist-info/entry_points.txt")
            and b"vacagent = vacagent.cli:main" in archive.read(name)
            for name in archive.namelist()
        ):
            raise SystemExit("Missing vacagent console entry point")


def check_source(path: Path):
    seen = set()
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            if member.uname not in ("", "root") or member.gname not in (
                "",
                "root",
                "wheel",
                "staff",
            ):
                raise SystemExit("Unexpected local account name in source archive headers")
            name = (
                PurePosixPath(member.name).relative_to(path.name.removesuffix(".tar.gz")).as_posix()
            )
            if member.isdir():
                continue
            if not member.isfile() or not (
                name in SOURCE_FILES or CODE.fullmatch(name) or SOURCE.fullmatch(name)
            ):
                raise SystemExit(f"Unexpected source member: {name}")
            check_content(name, archive.extractfile(member).read())
            seen.add(name)
    missing = (SOURCE_FILES | {"vacagent/cli.py", "scripts/check_release.py"}) - seen
    if missing:
        raise SystemExit(f"Missing source files: {sorted(missing)}")


def main(directory: Path):
    wheels, sources = list(directory.glob("*.whl")), list(directory.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sources) != 1:
        raise SystemExit("Expected one wheel and one source archive in the release directory")
    check_wheel(wheels[0])
    check_source(sources[0])
    print(f"Checked {wheels[0].name} and {sources[0].name}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("dist"))
