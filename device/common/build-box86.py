#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Keep the existing ARMhf board build command pinned to Box86."""
from box_runtime import main


if __name__ == "__main__":
    main(legacy=True)
