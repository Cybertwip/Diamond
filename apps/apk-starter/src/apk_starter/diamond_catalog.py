# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Display setup for Diamond's GTK collections."""
import os
import stat


class LauncherInput:
    """Private runner channel. Only a guest window should get pointer input."""

    def __init__(self, fd):
        self.fd = fd

    @classmethod
    def take(cls, name="DIAMOND_LAUNCHER_CONTROL_FD"):
        value = os.environ.pop(name, None)
        if value is None:
            return None  # Touchscreen or desktop.
        try:
            fd = int(value)
            if fd < 3:
                raise ValueError
            mode = os.fstat(fd).st_mode
            if not (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):
                raise ValueError
            os.set_inheritable(fd, False)
        except (ValueError, OverflowError, OSError) as exc:
            raise RuntimeError("Invalid launcher input channel") from exc
        return cls(fd)

    def __call__(self, active):
        if self.fd is not None:
            try:
                os.write(self.fd, b"P" if active else b"S")
            except OSError:
                pass  # The supervising runner may already be shutting down.

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def catalog_renderer():
    """Set up the tile window before GTK opens X11. Keep guest settings intact."""
    settings = dict(GSK_RENDERER="cairo", GDK_DISABLE="vulkan,gl", GTK_A11Y="none",
                    GSETTINGS_BACKEND="memory", PYTHONDONTWRITEBYTECODE="1")
    original = {key: os.environ.get(key) for key in settings}
    os.environ.update(settings)
    return original
