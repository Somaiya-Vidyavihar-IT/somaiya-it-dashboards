"""Which release is installed: the first line of collector/RELEASE, written by the install script."""
import os

RELEASE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "RELEASE")


def read(path=None):
    """The installed release, or "unknown" when the file is missing or blank (a development copy)."""
    try:
        with open(path or RELEASE_FILE, encoding="utf-8") as fh:
            return fh.readline().strip() or "unknown"
    except OSError:
        return "unknown"
