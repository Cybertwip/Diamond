#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Scope APT's binary package/source caches to one writable build directory.
# Callers retain their existing authenticated sources, lists and archive paths.
diamond_apt_cache_options() {
    local directory="$1"
    mkdir -p "$directory/archives/partial"
    directory=$(cd "$directory" && pwd -P)
    DIAMOND_APT_CACHE_OPTIONS=(
        -o "Dir::Cache=$directory"
        -o "Dir::Cache::pkgcache=$directory/pkgcache.bin"
        -o "Dir::Cache::srcpkgcache=$directory/srcpkgcache.bin"
        -o "Dir::Cache::archives=$directory/archives"
    )
}
