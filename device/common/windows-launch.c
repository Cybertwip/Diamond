// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Unprivileged entry point for the dashboard's Windows catalog.
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#define DIAMOND_WINDOWS_CATALOG 1
#include "debug-windows.h"

#ifdef DIAMOND_BOX64
#define SYSTEM_PE DIAMOND_WIN_LIB "/x86_64-windows"
#else
#define SYSTEM_PE DIAMOND_WIN_LIB "/i386-windows"
#endif

// Inspect the compound file's root storage. Documents, patches and transforms
// can have the same file signature, but do not have CLSID_MsiDatabase.
static int check_msi(int fd) {
    static const uint8_t clsid[16] = {0x84,0x10,0x0c,0,0,0,0,0,0xc0,0,0,0,0,0,0,0x46};
    unsigned char header[512], root[128];
    struct stat st;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) ||
        diamond_win_read(fd, header, sizeof header, 0) ||
        memcmp(header, "\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", 8) ||
        diamond_win_le16(header + 28) != 0xfffe) goto bad;
    unsigned version = diamond_win_le16(header + 26);
    unsigned shift = diamond_win_le16(header + 30);
    if (!((version == 3 && shift == 9) || (version == 4 && shift == 12))) goto bad;
    off_t directory = ((off_t)diamond_win_le32(header + 48) + 1) << shift;
    if (directory > st.st_size - (off_t)sizeof root ||
        diamond_win_read(fd, root, sizeof root, directory) || root[66] != 5 ||
        memcmp(root + 80, clsid, sizeof clsid)) goto bad;
    return 0;
bad:
    errno = ENOEXEC;
    return -1;
}

static int install_msi(int fd, const char *name) {
    if (check_msi(fd) || diamond_win_runtime_preflight() ||
        diamond_win_trusted_file(SYSTEM_PE "/msiexec.exe", 0, 0) ||
        diamond_win_trusted_file(SYSTEM_PE "/msi.dll", 0, 0)) return -1;
    // Use Wine's own installer and an absolute drive path. Keep the package
    // directory as cwd for external cabinets and pass the path as one argument.
    char directory[PATH_MAX], package[PATH_MAX];
    if (!getcwd(directory, sizeof directory)) return -1;
    if (strpbrk(directory, "\\:") ||
        snprintf(package, sizeof package, "Z:%s/%s", directory, name) >= (int)sizeof package) {
        errno = EINVAL;
        return -1;
    }
    for (char *c = package; *c; ++c) if (*c == '/') *c = '\\';
    char *args[] = {"/i", package, NULL};
    return diamond_win_run_pinned(fd, name, SYSTEM_PE "/msiexec.exe", args);
}

static int package_kind(const char *name) {
    if (strpbrk(name, "/\\:") || strlen(name) <= 4) return -1;
    const char *suffix = name + strlen(name) - 4;
    if (!strcasecmp(suffix, ".msi")) return 1;
    return !strcasecmp(suffix, ".exe") ? 0 : -1;
}

static int check_package(const char *name) {
    int msi = package_kind(name);
    if (msi < 0) return 2;
    int fd = open(name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return 1;
    int error = msi ? check_msi(fd) : diamond_debug_windows_pe32(fd);
    close(fd);
    return error ? 1 : 0;
}

int main(int argc, char **argv) {
    // One process per directory batch. Return a fixed-width mask so even
    // names containing newlines cannot change the result order.
    if (argc >= 3 && argc <= 130 && !strcmp(argv[1], "--check-many")) {
        for (int i = 2; i < argc; ++i)
            if (putchar(check_package(argv[i]) ? '0' : '1') == EOF) return 1;
        return fflush(stdout) ? 1 : 0;
    }
    if (argc == 2 && !strcmp(argv[1], "--warm-server")) {
        // Only the bundled server may run in the background. Do not take
        // an executable or a prefix path from the catalog.
        if (diamond_win_runtime_preflight() || chdir("/usr/lib/wine")) return 1;
        int fd = open(DIAMOND_WIN_SERVER, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
        if (fd < 0) return 1;
        diamond_win_run_pinned(fd, strrchr(DIAMOND_WIN_SERVER, '/') + 1, NULL, NULL);
        return 1;
    }
    if (argc != 3) return 2;
    if (!strcmp(argv[1], "--check")) return check_package(argv[2]);
    int msi = package_kind(argv[2]);
    if (msi < 0) return 2;
    int fd = open(argv[2], O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return 1;
    if (!strcmp(argv[1], "--update-prefix")) {
        // Only run the read-only runtime's own setup program with this flag.
        char directory[PATH_MAX];
        char *update[] = {"-u", NULL};
        if (strcmp(argv[2], "wineboot.exe") || !getcwd(directory, sizeof directory) ||
            strcmp(directory, SYSTEM_PE) || diamond_win_trusted_file(SYSTEM_PE "/wineboot.exe", 0, 0) ||
            diamond_win_runtime_preflight()) return 1;
        diamond_debug_windows_exec(fd, argv[2], update);
    } else if (msi && !strcmp(argv[1], "--install")) {
        install_msi(fd, argv[2]);
    } else if (!msi && !strcmp(argv[1], "--run")) {
#ifndef DIAMOND_BOX64
        // The installed CE game switches display modes and starts a video
        // before rendering the menu. Keep its first surface small on ARM32.
        // Never inject flags into an installer or into a USB deployment.
        char cwd[PATH_MAX];
        char *window[] = {"-window", "-width640", "-novideo", NULL};
        if (!strcasecmp(argv[2], "haloce.exe") && getcwd(cwd,sizeof cwd) &&
            !strncmp(cwd,DIAMOND_WIN_HOME "/",sizeof(DIAMOND_WIN_HOME))) {
            if (!diamond_win_runtime_preflight())
                diamond_debug_windows_exec(fd, argv[2], window);
            return 1;
        }
#endif
        // diamond_debug_windows_exec validates this pinned PE immediately
        // before dispatch. Only the trusted runtime needs a separate check.
        if (!diamond_win_runtime_preflight())
            diamond_debug_windows_exec(fd, argv[2], NULL);
    } else {
        return 2;
    }
    perror(msi ? "Windows installation" : "Windows launch");
    return 1;
}
