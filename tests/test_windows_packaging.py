"""Verify Windows release ZIP contents and checksums with a dummy executable."""
import hashlib
from pathlib import Path
import sys
import zipfile

from scripts import package_windows


def test_windows_release_contains_only_intended_files_and_valid_checksums(tmp_path, monkeypatch):
    root = tmp_path / "source"
    (root / "docs").mkdir(parents=True)
    (root / "build" / "windows-notices").mkdir(parents=True)
    (root / "docs" / "windows-desktop.fa.md").write_text("Guide", encoding="utf-8")
    (root / "build" / "windows-notices" / "THIRD-PARTY-NOTICES.txt").write_text("Notices", encoding="utf-8")
    (root / "LICENSE").write_text("License", encoding="utf-8")
    source = tmp_path / "program.exe"
    source.write_bytes(b"MZ test only")
    dest = tmp_path / "release"
    monkeypatch.setattr(package_windows, "ROOT", root)
    monkeypatch.setattr(package_windows, "DEST", dest)
    monkeypatch.setattr(sys, "argv", ["package_windows.py", str(source)])
    package_windows.main()
    assert {p.name for p in dest.iterdir()} == {
        "Ravinqa-Windows-x64.exe", "Ravinqa-Windows-x64.zip", "Readme-Windows.fa.md",
        "THIRD-PARTY-NOTICES.txt", "SHA256SUMS.txt",
    }
    with zipfile.ZipFile(dest / "Ravinqa-Windows-x64.zip") as archive:
        assert set(archive.namelist()) == {"Ravinqa-Windows-x64.exe", "Readme-Windows.fa.md",
                                           "LICENSE", "THIRD-PARTY-NOTICES.txt"}
        assert archive.read("Ravinqa-Windows-x64.exe") == source.read_bytes()
    for line in (dest / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines():
        expected, name = line.split("  ", 1)
        assert hashlib.sha256((dest / name).read_bytes()).hexdigest() == expected


def test_windows_smoke_annotation_never_includes_exception_text(monkeypatch, capsys):
    from windows_exe_smoke import annotate_failure
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    try:
        raise AssertionError("synthetic-secret\n    at /private/browser_readiness_usage.cjs:123:45")
    except AssertionError as exc:
        annotate_failure(exc)
    text = capsys.readouterr().out
    assert "::error title=Windows smoke failed::" in text
    assert "browser_readiness_usage.cjs:123" in text
    assert "synthetic-secret" not in text and "/private/" not in text
