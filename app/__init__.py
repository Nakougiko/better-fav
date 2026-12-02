"""Better Fav.

Downloader updates installed while running (see updater.py) live in <data dir>/pkgs and
take precedence over the copies shipped with the image or the virtual environment."""
import os
import sys
from pathlib import Path

PKGS_DIR = Path(os.environ.get("BF_DATA_DIR", "/data")) / "pkgs"
if PKGS_DIR.is_dir():
    sys.path.insert(0, str(PKGS_DIR))
