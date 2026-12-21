"""Collect installed distribution notices for the Windows executable and ZIP.

Run in the build environment after installing the runtime and build dependencies.
The manifest is also a record of resolved dependency versions, not a lockfile.
"""
from __future__ import annotations

from importlib import metadata
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "build" / "windows-notices" / "THIRD-PARTY-NOTICES.txt"


def distribution_notices(dist: metadata.Distribution) -> list[tuple[str, str]]:
    result = []
    for item in dist.files or ():
        parts = item.parts
        if not any(part.endswith(".dist-info") for part in parts):
            continue
        name = item.name.lower()
        if not (name.startswith(("license", "licence", "copying", "notice")) or "licenses" in parts):
            continue
        path = Path(dist.locate_file(item))
        if path.is_file():
            try:
                result.append((str(item), path.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                pass
    return sorted(result)


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "Ravinqa Windows preview - third-party notices and build dependencies\n",
        "The list includes the build tools as well as runtime libraries; it is not a lockfile.\n",
        "The app itself is Apache-2.0; its LICENSE accompanies this file.\n",
        "\n=== CPython 3.11 ===\n",
        (ROOT / "packaging" / "licenses" / "python-3.11-LICENSE.txt").read_text(encoding="utf-8"),
        "\n=== Resolved Python distributions ===\n",
    ]
    distributions = sorted(metadata.distributions(), key=lambda d: (d.metadata.get("Name") or "").lower())
    for dist in distributions:
        name = dist.metadata.get("Name") or "unknown"
        lines.append(f"\n--- {name} {dist.version} ---\n")
        expression = dist.metadata.get("License-Expression") or dist.metadata.get("License")
        if expression:
            lines.append(f"Declared license: {expression}\n")
        notices = distribution_notices(dist)
        if not notices:
            lines.append("No license text was present in this distribution's metadata.\n")
        for filename, text in notices:
            lines.extend((f"\n[{filename}]\n", text, "\n"))
    OUTPUT.write_text("".join(lines), encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(ROOT)} from {len(distributions)} installed distributions (Python {sys.version.split()[0]}).")


if __name__ == "__main__":
    main()
