"""Keep RAM64 build intermediates separate from ready-to-use files."""
from contextlib import contextmanager
from pathlib import Path
import tempfile

BUILD = Path(__file__).resolve().parents[1] / "build"
STAGE = BUILD / "stage/ram64"
APPS = BUILD / "package/ram64/apps"
BOARDS = BUILD / "package/ram64/boards"


@contextmanager
def publish(destination):
    """Prepare a complete platform or board in staging before replacing it."""
    STAGE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=STAGE) as scratch:
        new = Path(scratch) / "new"
        old = Path(scratch) / "old"
        new.mkdir()
        yield new
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            destination.rename(old)
        try:
            new.rename(destination)
        except OSError:
            if old.exists():
                old.rename(destination)
            raise
