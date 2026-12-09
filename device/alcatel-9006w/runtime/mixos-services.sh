#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# The Go supervisor owns and reaps service children; no PID-file signalling.
case "${1:-}" in
    start) exec /sbin/mixos-target services-start;;
    stop) exec /sbin/mixos-target services-stop;;
    *) printf 'Usage: mixos-services start|stop\n' >&2; exit 2;;
esac
