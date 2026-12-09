#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# dhcpcd has already configured IP addresses and routes. Share actual DNS with
# all private app namespaces using the same inode; never install public DNS
# guesses or change an OEM filesystem.
set -eu
case "${interface:-}" in wlan[0-9]|wlp*) ;; *) exit 0;; esac
case "${reason:-}" in
    BOUND|RENEW|REBIND|REBOOT|INFORM|STATIC)
        file=/run/diamond-services/resolv.conf
        [ -f "$file" ] && [ ! -L "$file" ] || exit 1
        { printf '# DNS supplied by the active Wi-Fi lease\n'
          count=0
          for address in ${new_domain_name_servers:-}; do
              case "$address" in ''|*[!0-9a-fA-F:.]*) continue;; esac
              count=$((count+1)); [ "$count" -le 6 ] || break
              printf 'nameserver %s\n' "$address"
          done
        } >"$file"
        ;;
    EXPIRE|FAIL|STOP|NOCARRIER)
        printf '# No active Wi-Fi lease\n' >/run/diamond-services/resolv.conf
        ;;
esac
