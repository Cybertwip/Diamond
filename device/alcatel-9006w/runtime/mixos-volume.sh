#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
case "${1:-}" in up|down|mute|status) [ "$#" = 1 ] || exit 2;; *) echo 'Usage: mixos-volume up|down|mute|status' >&2; exit 2;; esac
exec /sbin/mixos-app service diamond-audio "$1"
