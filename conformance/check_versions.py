from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SOURCES = [
    ("java/pom.xml", r"<artifactId>qti-neon</artifactId>\s*<version>([^<]+)</version>"),
    ("java/src/main/java/com/quietterminal/neon/core/NeonVersion.java", r'LIBRARY_VERSION = "([^"]+)"'),
    ("python/pyproject.toml", r'^version = "([^"]+)"'),
    ("python/src/qti_neon/__init__.py", r'^__version__ = "([^"]+)"'),
    ("js-ts/src/index.ts", r'LIBRARY_VERSION = "([^"]+)"'),
    ("go/VERSION", r"^(\S+)"),
    ("go/protocol.go", r'const LibraryVersion = "([^"]+)"'),
    ("godot/addons/qti_neon/plugin.cfg", r'^version="([^"]+)"'),
    ("godot/addons/qti_neon/NeonLifecycle.gd", r'const LIBRARY_VERSION := "([^"]+)"'),
    ("godot/project.godot", r'^config/version="([^"]+)"'),
]


def main() -> int:
    found: dict[str, str] = {}
    for rel, pattern in SOURCES:
        text = (ROOT / rel).read_text(encoding="utf-8")
        m = re.search(pattern, text, re.MULTILINE)
        found[rel] = m.group(1) if m else "<missing>"
    pkg = json.loads((ROOT / "js-ts/package.json").read_text(encoding="utf-8"))
    found["js-ts/package.json"] = pkg["version"]
    lock = ROOT / "js-ts/package-lock.json"
    if lock.exists():
        found["js-ts/package-lock.json"] = json.loads(lock.read_text(encoding="utf-8"))["version"]

    versions = set(found.values())
    width = max(map(len, found))
    for rel, version in found.items():
        print(f"{rel:<{width}}  {version}")
    if len(versions) != 1:
        print(f"\nMISMATCH: {sorted(versions)}")
        return 1
    print(f"\nAll {len(found)} declare {versions.pop()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
