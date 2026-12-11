#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Resolve the Win32 image feature identically on the host and both builders."""
import os
import sys


def win32_setting(environ=None):
    env = os.environ if environ is None else environ
    for key in ("DIAMOND_WIN32", "DIAMOND_WINE32"):
        if key in env:
            value = env[key]
            if value not in ("0", "1"):
                raise ValueError(f"{key} must be 0 or 1")
            return value
    return "1"


if __name__ == "__main__":
    try:
        print(win32_setting())
    except ValueError as error:
        sys.exit(str(error))
