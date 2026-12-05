"""Package a tested Windows EXE, notices and SHA-256 checksums for release."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "dist" / "release"
EXE_NAME = "Ravinqa-Windows-x64.exe"
ZIP_NAME = "Ravinqa-Windows-x64.zip"


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/package_windows.py path/to/Ravinqa-Windows-x64.exe")
    source = Path(sys.argv[1]).resolve()
    if not source.is_file() or source.suffix.lower() != ".exe":
        raise SystemExit("A built Windows executable is required.")
    notice = ROOT / "build" / "windows-notices" / "THIRD-PARTY-NOTICES.txt"
    if not notice.is_file():
        raise SystemExit("Third-party notices are missing; run scripts/windows_notices.py first.")
    DEST.mkdir(parents=True, exist_ok=True)
    executable = DEST / EXE_NAME
    shutil.copy2(source, executable)
    shutil.copy2(notice, DEST / "THIRD-PARTY-NOTICES.txt")
    shutil.copy2(ROOT / "docs" / "windows-desktop.fa.md", DEST / "Readme-Windows.fa.md")
    archive = DEST / ZIP_NAME
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as output:
        output.write(executable, EXE_NAME)
        output.write(ROOT / "docs" / "windows-desktop.fa.md", "Readme-Windows.fa.md")
        output.write(ROOT / "LICENSE", "LICENSE")
        output.write(notice, "THIRD-PARTY-NOTICES.txt")
    files = [executable, archive, DEST / "THIRD-PARTY-NOTICES.txt", DEST / "Readme-Windows.fa.md"]
    (DEST / "SHA256SUMS.txt").write_text("".join(f"{digest(path)}  {path.name}\n" for path in files), encoding="ascii")
    print(f"Prepared {len(files)} files and SHA256SUMS.txt in {DEST}")


if __name__ == "__main__":
    main()
