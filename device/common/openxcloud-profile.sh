#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Both the builder and its caller must agree on the output directory.
diamond_openxcloud_target() {
    case "${DIAMOND_OPENXCLOUD_FAST_DEV-1}" in
        1) printf '%s/target-fast-dev\n' "$1" ;;
        0) printf '%s/target\n' "$1" ;;
        *) echo 'DIAMOND_OPENXCLOUD_FAST_DEV must be 0 or 1' >&2; return 2 ;;
    esac
}
diamond_openxcloud_profile() {
    local target
    target=$(diamond_openxcloud_target "$1") || return
    export CARGO_TARGET_DIR="$target"
    if [[ "${DIAMOND_OPENXCLOUD_FAST_DEV-1}" == 1 ]]; then
        export CARGO_PROFILE_RELEASE_OPT_LEVEL=2
        export CARGO_PROFILE_RELEASE_LTO=off
        export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
        export CARGO_PROFILE_RELEASE_DEBUG=0
        export CARGO_PROFILE_RELEASE_INCREMENTAL=true
    fi
    printf 'OpenXCloud Cargo target: %s\n' "$CARGO_TARGET_DIR"
}
