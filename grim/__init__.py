"""GrimLang compiler package."""

from pathlib import Path

_version_file = Path(__file__).resolve().parent.parent / "VERSION"
try:
    __version__ = _version_file.read_text(encoding="utf-8").strip()
except OSError:
    # Installed/copied package without the repository VERSION file.
    __version__ = "0.1.0"
