# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Display setup for Diamond's GTK collections."""
import os


def catalog_renderer():
    """Set up the tile window before GTK opens X11. Keep guest settings intact."""
    settings = dict(GSK_RENDERER="cairo", GDK_DISABLE="vulkan,gl", GTK_A11Y="none",
                    GSETTINGS_BACKEND="memory", PYTHONDONTWRITEBYTECODE="1")
    original = {key: os.environ.get(key) for key in settings}
    os.environ.update(settings)
    return original
