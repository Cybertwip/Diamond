/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Offline, Linux only. Compile with -I../tools -lresolv and run as root.
 * The fake DHCP lease and both app layouts live on a private tmpfs. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <assert.h>
#include <grp.h>
#include <resolv.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include "app-resolver.h"

static void lease(const char *value)
{
    int fd = open("host/new", O_CREAT | O_EXCL | O_WRONLY, 0600);
    assert(fd >= 0 && write(fd, value, strlen(value)) == (ssize_t)strlen(value));
    assert(!close(fd) && !rename("host/new", "host/resolv.conf"));
}

static void guest(const char *content, const char *address)
{
    pid_t child = fork();
    assert(child >= 0);
    if (!child) {
        assert(!chroot("app") && !chdir("/"));
        assert(!setgroups(0, NULL) && !setgid(65534) && !setuid(65534));
        int fd = open("/etc/resolv.conf", O_RDONLY);
        char value[256] = {0};
        assert(fd >= 0 && read(fd, value, sizeof value) == (ssize_t)strlen(content));
        assert(!strcmp(value, content) && !close(fd));
        assert(open("/etc/resolv.conf", O_WRONLY) < 0);
        if (address) {
            assert(res_init() == 0 && _res.nscount > 0);
            assert(_res.nsaddr_list[0].sin_addr.s_addr == inet_addr(address));
        }
        _exit(0);
    }
    int status;
    assert(waitpid(child, &status, 0) == child && status == 0);
}

int main(void)
{
    assert(!geteuid() && !unshare(CLONE_NEWNS));
    assert(!mount(NULL, "/", NULL, MS_PRIVATE | MS_REC, NULL));
    char dir[] = "resolver-test-XXXXXX";
    assert(mkdtemp(dir) && !mount("test", dir, "tmpfs", MS_NODEV | MS_NOSUID, "mode=0755,size=1m"));
    assert(!chdir(dir));
    umask(0022);
    assert(!mkdir("app", 0755) && !mkdir("app/etc", 0755) && !mkdir("app/tmp", 01777) && !mkdir("host", 0700));
    int host = open("host", O_DIRECTORY | O_RDONLY | O_CLOEXEC);
    const char *target = "app/tmp/resolv.conf", *config = "app/etc/resolv.conf";
    assert(host >= 0 && !close(open(config, O_CREAT | O_EXCL | O_WRONLY, 0644)));
    const char *initial = "nameserver 192.0.2.10\nnameserver 192.0.2.11\n";
    const char *next = "nameserver 192.0.2.2\n";
    lease(initial);
    umask(0077);
    assert(!prepare_resolver(host, target, config));
    guest(initial, "192.0.2.10");
    lease(next);
    assert(!refresh_resolver(host, target));
    guest(next, "192.0.2.2");
    assert(!unlink("host/resolv.conf") && !refresh_resolver(host, target));
    guest("", NULL);
    lease(initial);
    assert(!refresh_resolver(host, target));
    guest(initial, "192.0.2.10");
    assert(!umount(config) && !unlink(config) && !unlink(target));
    assert(!symlink("/tmp/resolv.conf", config));
    assert(!prepare_resolver(host, target, config));
    guest(initial, "192.0.2.10");
    assert(!close(host) && !chdir("..") && !umount(dir) && !rmdir(dir));
    puts("Guest DNS, lease renewal, disconnect, reconnect and legacy symlink passed");
}
