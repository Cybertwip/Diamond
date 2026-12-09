#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# The verified apps image owns the matching supervisor and ARMhf runtime.
if [ ! -x /opt/mixos/bin/mixos-app-supervisor ]; then
    printf 'mixos-app: the matching verified apps image is not mounted; run mixos-status.\n' >&2
    exit 1
fi
exec /opt/mixos/bin/mixos-app-supervisor "$@"
