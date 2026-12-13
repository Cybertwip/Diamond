// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Unprivileged entry point for the dashboard's SD card Windows catalog.
#define _GNU_SOURCE
#include "debug-windows.h"

int main(int argc, char **argv) {
    if (argc != 3 || strchr(argv[2], '/') || !*argv[2]) return 2;
    int fd = open(argv[2], O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return 1;
    if (!strcmp(argv[1], "--check")) return diamond_debug_windows_pe32(fd) ? 1 : 0;
    if (strcmp(argv[1], "--run")) return 2;
    // Revalidate the selected file and use the same trusted Wine, Box and
    // per-app profile checks as USB-deployed Windows programs.
    if (diamond_debug_windows_preflight(fd) || diamond_debug_windows_exec(fd, argv[2], NULL)) {
        perror("Windows launch");
        return 1;
    }
    return 0;
}
