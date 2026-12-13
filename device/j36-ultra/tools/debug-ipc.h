/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_DEBUG_IPC_H
#define DIAMOND_DEBUG_IPC_H
#include <sys/socket.h>
#include <sys/un.h>

struct dashboard_call {
    int fd;
    char path[sizeof(((struct sockaddr_un *)0)->sun_path)];
};

static void dashboard_close(struct dashboard_call *call)
{
    if (call->fd >= 0) close(call->fd);
    if (*call->path) unlink(call->path);
    call->fd = -1;
    call->path[0] = 0;
}

static int dashboard_send(struct dashboard_call *call, const char *server, const char *message)
{
    static unsigned serial;
    struct sockaddr_un address = { .sun_family = AF_UNIX };
    int n = snprintf(address.sun_path, sizeof address.sun_path, "%s.%ld.%u", server, (long)getpid(), ++serial);
    if (n < 0 || (size_t)n >= sizeof address.sun_path) { errno = ENAMETOOLONG; return -1; }
    call->fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (call->fd < 0) return -1;
    if (bind(call->fd, (struct sockaddr *)&address, sizeof address)) goto failed;
    strcpy(call->path, address.sun_path);
    if (chmod(call->path, 0600)) goto failed;
    strcpy(address.sun_path, server);
    if (connect(call->fd, (struct sockaddr *)&address, sizeof address) ||
        send(call->fd, message, strlen(message), 0) < 0) goto failed;
    return 0;
failed: {
        int error = errno;
        dashboard_close(call);
        errno = error;
        return -1;
    }
}
#endif
