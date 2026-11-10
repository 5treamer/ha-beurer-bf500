"""Copy the integration into the installer add-on (its Docker build only sees its own folder).

Run after every change to custom_components/beurer_bf500:  python3 scripts/sync_addon.py
tests/test_addon.py fails while the two copies differ.
"""

from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "custom_components" / "beurer_bf500"
DEST = ROOT / "beurer_bf500_installer" / "beurer_bf500"

shutil.rmtree(DEST, ignore_errors=True)
shutil.copytree(SRC, DEST, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
print(f"copied {SRC.relative_to(ROOT)} -> {DEST.relative_to(ROOT)}")
