# Shared kernel compiler cache

The existing bare-Git download mirror remains shared. Each board continues to
patch an independent source worktree, resolve its own configuration, build into
its own Kbuild output directory, and publish through the existing release
checks. The new cache shares only individual compiler results that ccache
can prove have identical inputs; it does not reuse whole boot images,
.config files, modules, or output directories.

Use the usual `make j36-ultra` and `make alcatel-pixi7` commands. Linux builds
with `ccache` on PATH use the shared build cache; macOS uses ccache on the
Multipass Linux worker, not on the Mac. The wrapper logs the selected directory.
Its namespace includes Kbuild architecture, GCC target triplet, and the
contents of GCC, its C frontend and assembler. Each namespace has a 2 GB
cap. The cache checks the compiler content and preprocessed input without
path or header relaxations, remote storage or hardlinked outputs. Worktree
paths or embedded build paths can limit reuse. Identical content and flags
can be reused; different board patches, configs, or compilers must miss.

Without an available tool or writable owner-controlled cache, the builders
compile normally. Set `DIAMOND_KERNEL_CCACHE=0` to opt out. Direct Linux kernel
builders use the absolute `DIAMOND_SHARED_BUILD_CACHE` path if supplied, then
an absolute legacy `CCACHE_DIR`, otherwise `~/diamond-work/shared-build-cache`.
The effective `kernel-ccache/` namespace can be inspected using
`CCACHE_DIR='<directory from the log>' ccache --show-stats`. No cache entry
is required to recover a failed build.

The unit tests exercise cache policy, architecture separation, toolchain
invalidation, uncached fallback, and real GNU Make in isolated output dirs.
They do not recreate either board's full ARM32 firmware build.
