// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/klog.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include "debug-app.h"
#include <termios.h>
#include <unistd.h>

#define LIMIT (64 * 1024)
static char reply[LIMIT + 1];

static int log_tail(const char *path)
{
    struct stat info;
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return -1;
    int n = -1;
    if (fstat(fd, &info) == 0 && S_ISREG(info.st_mode))
        n = pread(fd, reply, LIMIT, info.st_size > LIMIT ? info.st_size - LIMIT : 0);
    close(fd);
    return n;
}

static void field(FILE *out, const char *label, const char *path)
{
    char value[256];
    FILE *file = fopen(path, "r");
    if (file && fgets(value, sizeof value, file)) {
        value[strcspn(value, "\r\n")] = 0;
        fprintf(out, "%s: %s\n", label, value);
    }
    if (file) fclose(file);
}

static int snapshot(const char *command, int app_storage)
{
    if (!strcmp(command, "hello")) return snprintf(reply, sizeof reply, "MixOS J36 debug 1\n");
    if (!strcmp(command, "capabilities"))
        return snprintf(reply, sizeof reply, "%s\n", app_storage ? "pair-v1 files-v2 apps-v2 dirs-v3 packages-v3 manifest-v1 space-v1 logs-v3 control-v1 argv-v1 identity-v1" : "pair-v1 identity-v1 flash-diagnostics");
    if (!strcmp(command,"identity")) {
        FILE *out=fmemopen(reply,sizeof reply,"w");
        if (!out) return -1;
        fputs("Name: Virtua J36 Ultra\nPlatform: linux\nArchitecture: armv7hf\n",out);
        field(out,"Version","/firmware-version");
        field(out,"Serial","/run/j36/usb-serial");
        int n=ftell(out);
        fclose(out);
        return n;
    }
    if (!strcmp(command, "kernel")) return klogctl(3, reply, LIMIT); // read without clearing
    if (!strcmp(command, "browser")) return log_tail("/usb/config/browser.log");
    if (!strcmp(command, "xbox")) return log_tail("/usb/config/xbox.log");
    if (!strcmp(command, "media")) return log_tail("/usb/config/media.log");
    if (!strcmp(command, "dashboard-crash")) return log_tail("/usb/config/dashboard-crash.log");
    if (!strcmp(command, "init-crash")) {
        int n = log_tail("/run/mixos-runtime-fault");
        return n >= 0 ? n : log_tail("/usb/config/init-crash.log");
    }
    if (!strcmp(command, "last-kernel")) return log_tail("/usb/config/last-kernel.log");
    if (!strcmp(command, "pc-log")) return log_tail("/usb/config/pc-mode.log");
    if (strcmp(command, "status") && strcmp(command, "usb") && strcmp(command, "power")) {
        errno = EINVAL;
        return -1;
    }
    FILE *out = fmemopen(reply, sizeof reply, "w");
    if (!out) return -1;
    if (!strcmp(command, "status")) {
        field(out, "MixOS Virtua firmware", "/firmware-version");
        FILE *cmdline = fopen("/proc/cmdline", "r");
        char option[256];
        while (cmdline && fscanf(cmdline, "%255s", option) == 1) {
            unsigned long ms;
            if (sscanf(option,"mixos.lk_ms=%lu",&ms)==1) fprintf(out,"LK loading and verification (ms): %lu\n",ms);
            if (sscanf(option,"mixos.lk_read_ms=%lu",&ms)==1) fprintf(out,"LK eMMC reads (ms): %lu\n",ms);
            if (sscanf(option,"mixos.lk_verify_ms=%lu",&ms)==1) fprintf(out,"LK SHA-1 (ms): %lu\n",ms);
        }
        if (cmdline) fclose(cmdline);
        field(out, "Online CPUs", "/sys/devices/system/cpu/online");
        field(out, "Present CPUs", "/sys/devices/system/cpu/present");
        field(out, "Uptime", "/proc/uptime");
        field(out, "Recovery", "/run/mixos-recovery-reason");
        field(out, "Settings volume", "/run/mixos-preferences-volume");
        field(out, "Settings storage error", "/run/mixos-preferences-error");
        field(out, "First dashboard frame (s)", "/first-dashboard-frame");
        struct statvfs space;
        if (app_storage && !statvfs(DEBUG_APPS,&space))
            fprintf(out,"SD deployment space (MiB): %llu\n",(unsigned long long)space.f_bavail*space.f_frsize/1048576);
    }
    if (strcmp(command, "power")) {
        field(out, "Storage mode", "/storage-mode");
        field(out, "Storage error", "/storage-error");
        field(out, "USB debug error", "/run/mixos-debug-error");
        fprintf(out, "VIRTUA exported: %s\n", access("/storage-exported", F_OK) ? "no" : "yes");
        DIR *udcs = opendir("/sys/class/udc");
        if (udcs) {
            struct dirent *ent;
            while ((ent = readdir(udcs))) {
                if (ent->d_name[0] == '.') continue;
                const char *attrs[] = {"state", "current_speed", "function"};
                for (unsigned i = 0; i < sizeof attrs / sizeof attrs[0]; ++i) {
                    char path[512];
                    snprintf(path, sizeof path, "/sys/class/udc/%s/%s", ent->d_name, attrs[i]);
                    field(out, attrs[i], path);
                }
            }
            closedir(udcs);
        }
    }
    if (strcmp(command, "usb")) {
        field(out, "Battery (%)", "/sys/class/power_supply/battery/capacity");
        field(out, "Battery status", "/sys/class/power_supply/battery/status");
        field(out, "Battery (uV)", "/sys/class/power_supply/battery/voltage_now");
        field(out, "Battery (uA)", "/sys/class/power_supply/battery/current_now");
        field(out, "Power source", "/sys/class/power_supply/usb/source_kind");
        field(out, "Charger input present", "/sys/class/power_supply/usb/charger_present");
        field(out, "OTG VBUS", "/sys/class/power_supply/usb/otg_vbus_present");
    }
    int length = ftell(out);
    fclose(out);
    return length;
}

static int send_all(int fd, const char *p, int n)
{
    while (n > 0) {
        struct pollfd pollfd = { .fd = fd, .events = POLLOUT };
        if (poll(&pollfd, 1, 2000) <= 0 || !(pollfd.revents & POLLOUT)) return -1;
        ssize_t written = write(fd, p, n);
        if (written < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (written <= 0) return -1;
        p += written;
        n -= written;
    }
    return 0;
}

#include "debug-files.h"
#include "debug-pair.h"

static void serve(int fd, const struct debug_paths *paths, const struct trust_paths *trust)
{
    struct termios tty;
    if (tcgetattr(fd, &tty) < 0) return;
    cfmakeraw(&tty);
    if (tcsetattr(fd, TCSANOW, &tty) < 0) return;
    char cmd[1024];
    size_t used = 0;
    struct pairing pair = { .consent.fd = -1 };
    struct package_upload package = {0};
    for (;;) {
        struct pollfd pfd = { .fd = fd, .events = POLLIN };
        int ready = poll(&pfd, 1, used ? 3000 : *package.path ? 120000 : -1);
        if (ready < 0 && errno == EINTR) continue;
        if (ready <= 0 || !(pfd.revents & POLLIN)) break;
        char ch;
        if (read(fd, &ch, 1) != 1) break;
        if (ch != '\n') {
            if (!ch || used + 1 >= sizeof cmd) break;
            cmd[used++] = ch;
            continue;
        }
        if (used && cmd[used-1] == '\r') used--;
        cmd[used] = 0;
        used = 0;
        if (!strncmp(cmd, "MIXDBG/2 ", 9)) {
            if (!pair.authorized) {
                if (v2_reply(fd,"ERR","Pair this computer with the handheld first")) break;
            } else if (paths ? transfer(fd, cmd+9, paths, &package) : v2_reply(fd,"ERR","MixOS app storage is offline. Insert a valid VIRTUA SD card.")) break;
        } else if (!strncmp(cmd, "MIXDBG/1 ", 9)) {
            char *command = cmd+9;
            if (!strcmp(command,"hello") || !strcmp(command,"challenge")) {
                pairing_reset(&pair);
                discard_package(&package);
            }
            int n = pairing_command(&pair,command,trust);
            if (n == -2) {
                if (pair.authorized || !strcmp(command,"hello") || !strcmp(command,"capabilities") || !strcmp(command,"identity"))
                    n = snapshot(command,paths != NULL);
                else { errno=EACCES; n=-1; }
            }
            const char *status = n < 0 ? "ERR" : "OK";
            if (n < 0) n = snprintf(reply, sizeof reply, "%s\n", strerror(errno));
            char header[64];
            int size = snprintf(header, sizeof header, "MIXDBG/1 %s %d\n", status, n);
            if (send_all(fd, header, size) || send_all(fd, reply, n)) break;
        }
    }
    discard_package(&package);
    pairing_reset(&pair);
}

#include "ctw.h"

int main(int argc, char **argv)
{
    if (argc >= 2 && !strncmp(argv[1],"--ctw-",6)) return update_command(argc,argv);
    const struct debug_paths paths = { DEBUG_FILES, DEBUG_APPS, DEBUG_LAUNCH };
    const struct trust_paths trust = { "/run/mixos-userdata/mixos/paired-hosts", "/run/j36/paired-hosts",
        "/run/mixos-preferences-ready", DEBUG_LAUNCH };
    int flash = argc == 2 && !strcmp(argv[1], "--flash");
    if (argc != 1 && !flash) return 2;
    if (!flash) {
        int files = directory_at(AT_FDCWD, paths.files, 0);
        if (files < 0) flash = 1;
        else {
            if (fchown(files, 0, 65534) || fchmod(files, 02770)) perror("Debug exchange directory");
            close(files);
        }
        int apps = directory_at(AT_FDCWD, paths.apps, 0);
        if (apps < 0) flash = 1;
        else {
            if (flock(apps, LOCK_EX|LOCK_NB)) { perror("Debug app store in use"); return 1; }
            if (fchown(apps, 0, 0) || fchmod(apps, 0755)) perror("Debug apps directory");
            DIR *entries=fdopendir(dup(apps));
            if (entries) {
                struct dirent *e;
                while ((e=readdir(entries)))
                    if (!strncmp(e->d_name,".mixdbg-pkg-",12)) remove_app_at(apps,e->d_name);
                closedir(entries);
            }
        }
    }
    for (;;) {
        int fd = open("/dev/ttyGS0", O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
        if (fd >= 0) { serve(fd, flash ? NULL : &paths,&trust); close(fd); }
        usleep(200000);
    }
}
