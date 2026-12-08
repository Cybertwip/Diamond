#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
set -euo pipefail
diamond_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# The Python builder discovers only the 9006W input directory, validates any
# capture manifest and honors the outer make -jN through MAKEFLAGS.
exec "${DIAMOND_PYTHON:-python3}" "$diamond_root/device/alcatel-9006w/build.py" "$@"
