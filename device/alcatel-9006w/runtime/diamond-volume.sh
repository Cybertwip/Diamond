#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
case "${1:-}" in
    up|down|mute|status) [ "$#" = 1 ] || exit 2;;
    set)
        [ "$#" = 2 ] || exit 2
        case "$2" in [0-9]|[0-7][0-9]|8[0-4]) ;; *) exit 2;; esac;;
    *) echo 'Usage: diamond-volume up|down|mute|status | set GAIN (0..84)' >&2; exit 2;;
esac
exec /sbin/diamond-app service diamond-audio "$@"
