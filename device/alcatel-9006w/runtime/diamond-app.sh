#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# The verified apps image owns the matching supervisor and ARMhf runtime.
if [ ! -x /opt/diamond/bin/diamond-app-supervisor ]; then
    printf 'diamond-app: the matching verified apps image is not mounted; run diamond-status.\n' >&2
    exit 1
fi
exec /opt/diamond/bin/diamond-app-supervisor "$@"
