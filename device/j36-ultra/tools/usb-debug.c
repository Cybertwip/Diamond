// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/klog.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/wait.h>
#ifdef DIAMOND_DEBUG_PIXI7
#include <sys/ioctl.h>
#include <sys/vfs.h>
#include <linux/magic.h>
#define DEBUG_HELLO "Diamond Pixi7 debug 1\n"
#define DEBUG_NAME "Alcatel Pixi 7 (9006W)"
#define DEBUG_RUNTIME "/opt/diamond/runtime"
#define DEBUG_VERSION "/run/diagnostics/dashboard-ui-revision"
#define DEBUG_SERIAL "/run/diamond-usb-debug/serial"
#define DEBUG_OFFLINE "Verified Pixi 7 internal ext4 app storage is unavailable."
#else
#define DIAMOND_DEPLOY_LAN
#include "panel-capture.h"
#include "stream-pad.h"
#include "stream-output.h"
#define DEBUG_HELLO "Diamond J36 debug 1\n"
#define DEBUG_NAME "Virtua J36 Ultra"
#define DEBUG_RUNTIME "/usb/system/apps"
#define DEBUG_VERSION "/firmware-version"
#define DEBUG_SERIAL "/run/j36/usb-serial"
#define DEBUG_OFFLINE "Diamond app storage is offline. Insert a valid VIRTUA SD card."
#endif
#ifndef UPDATE_CLIENT
#define UPDATE_CLIENT "/opt/diamond/runtime/usr/bin/diamond-ota"
#endif
#include "debug-app.h"
#include "../../common/debug-apk.h"
#ifdef DIAMOND_BOX64
#include "../../common/debug-windows.h"
#endif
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
    char value[512];
    FILE *file = fopen(path, "r");
    if (file && fgets(value, sizeof value, file)) {
        value[strcspn(value, "\r\n")] = 0;
        fprintf(out, "%s: %s\n", label, value);
    }
    if (file) fclose(file);
}

static int debug_guest_ready(enum debug_app_kind kind)
{
    if (kind==DEBUG_APP_APK) return !diamond_debug_apk_available(DEBUG_RUNTIME);
    if (kind==DEBUG_APP_WINDOWS)
#ifdef DIAMOND_BOX64
        return !access(DEBUG_RUNTIME DIAMOND_WIN_BOX,X_OK) &&
            !access(DEBUG_RUNTIME "/opt/diamond/wow64-runtime.squashfs",R_OK);
#else
        return !access(DEBUG_RUNTIME "/usr/bin/box86",X_OK) &&
            !access(DEBUG_RUNTIME "/usr/lib/wine/wine",X_OK) &&
            !access(DEBUG_RUNTIME "/usr/lib/wine/wineserver32",X_OK) &&
            !access(DEBUG_RUNTIME "/usr/lib/i386-linux-gnu/wine/i386-unix/ntdll.so",R_OK) &&
            !access(DEBUG_RUNTIME "/usr/lib/i386-linux-gnu/wine/i386-windows/kernel32.dll",R_OK);
#endif
    return kind==DEBUG_APP_LINUX;
}

#ifdef DIAMOND_DEPLOY_LAN
#ifndef DEBUG_UDC_DIR
#define DEBUG_UDC_DIR "/sys/class/udc"
#endif
static int slow_debug_link(void)
{
    DIR *dir=opendir(DEBUG_UDC_DIR);
    if (!dir) return 0;
    struct dirent *entry;
    int slow=0;
    while (!slow && (entry=readdir(dir))) {
        if (entry->d_name[0]=='.') continue;
        char path[512], speed[32];
        snprintf(path,sizeof path,"%s/current_speed",entry->d_name);
        int fd=openat(dirfd(dir),path,O_RDONLY|O_CLOEXEC);
        if (fd<0) continue;
        ssize_t n=read(fd,speed,sizeof speed-1);
        close(fd);
        if (n<=0) continue;
        speed[n]=0;
        speed[strcspn(speed,"\r\n")]=0;
        slow=!strcmp(speed,"full-speed");
    }
    closedir(dir);
    return slow;
}
#endif

static int snapshot(const char *command, int app_storage)
{
    if (!strcmp(command, "hello")) return snprintf(reply, sizeof reply, DEBUG_HELLO);
    if (!strcmp(command, "capabilities")) {
        if (!app_storage) return snprintf(reply,sizeof reply,"pair-v1 identity-v1 flash-diagnostics\n");
        return snprintf(reply,sizeof reply,
            "pair-v1 files-v2 apps-v2 dirs-v3 packages-v3 manifest-v1 space-v1 logs-v3 control-v1 argv-v1 identity-v1 typed-apps-v1 apkm-v1"
#ifndef DIAMOND_DEBUG_PIXI7
            " video-dvf1 video-pad1 video-av1 video-pad2 resume-v1%s"
#endif
            "%s%s%s\n",
#ifdef DIAMOND_DEPLOY_LAN
            access(UPDATE_CLIENT,X_OK) ? "" : slow_debug_link() ? " lan-data-v1" : " lan-chunks-v1",
#endif
            !access(UPDATE_CLIENT,X_OK) ? " app-update-v1" : "",
            debug_guest_ready(DEBUG_APP_APK) ? " apk-install-v1 apkm-install-v1" : "",
            debug_guest_ready(DEBUG_APP_WINDOWS) ? " windows-runtime-v1" : "");
    }
    if (!strcmp(command,"identity")) {
        FILE *out=fmemopen(reply,sizeof reply,"w");
        if (!out) return -1;
        fputs("Name: " DEBUG_NAME "\nPlatform: linux\nArchitecture: armv7hf\n",out);
        field(out,"Version",DEBUG_VERSION);
        field(out,"Serial",DEBUG_SERIAL);
        int n=ftell(out);
        fclose(out);
        return n;
    }
    if (!strcmp(command, "kernel")) return klogctl(3, reply, LIMIT); // read without clearing
#ifdef DIAMOND_DEBUG_PIXI7
    if (!strcmp(command,"dashboard-crash")) return log_tail("/run/diagnostics/diamond.log");
    if (!strcmp(command,"init-crash")) return log_tail("/run/diagnostics/boot.log");
    if (!strcmp(command,"last-kernel")) return log_tail("/run/diagnostics/dmesg.log");
    if (!strcmp(command,"pc-log")) return log_tail("/run/diagnostics/usb-mode.log");
    if (!strcmp(command,"services")) return log_tail("/run/diagnostics/services-state.json");
    if (!strcmp(command,"modem")) return log_tail("/run/diagnostics/modem-health.json");
    if (!strcmp(command,"wifi")) return log_tail("/run/diagnostics/wifi-regdb.json");
    if (!strcmp(command,"audio")) return log_tail("/run/diamond-audio/status.json");
    if (!strcmp(command,"gamepad")) return log_tail("/run/diagnostics/usb-gamepad.log");
    if (!strcmp(command,"storage")) return log_tail("/run/diamond-data/status.json");
    if (!strcmp(command,"xbox") || !strcmp(command,"media")) return log_tail("/run/diagnostics/apps-runtime.log");
#else
    if (!strcmp(command, "browser")) return log_tail("/usb/config/browser.log");
    if (!strcmp(command, "xbox")) return log_tail("/usb/config/xbox.log");
    if (!strcmp(command, "media")) return log_tail("/usb/config/media.log");
    if (!strcmp(command, "dashboard-crash")) return log_tail("/usb/config/dashboard-crash.log");
    if (!strcmp(command, "init-crash")) {
        int n = log_tail("/run/diamond-runtime-fault");
        return n >= 0 ? n : log_tail("/usb/config/init-crash.log");
    }
    if (!strcmp(command, "last-kernel")) return log_tail("/usb/config/last-kernel.log");
    if (!strcmp(command, "pc-log")) return log_tail("/usb/config/pc-mode.log");
#endif
    if (strcmp(command, "status") && strcmp(command, "usb") && strcmp(command, "power")) {
        errno = EINVAL;
        return -1;
    }
    FILE *out = fmemopen(reply, sizeof reply, "w");
    if (!out) return -1;
    if (!strcmp(command, "status")) {
        field(out, "Firmware", DEBUG_VERSION);
#ifdef DIAMOND_DEBUG_PIXI7
        field(out, "Storage", "/run/diamond-storage-kind");
        field(out, "SD card", "/run/diamond-sd-ready");
        field(out, "SD library error", "/run/diamond-sd-library-error");
#else
        FILE *cmdline = fopen("/proc/cmdline", "r");
        char option[256];
        while (cmdline && fscanf(cmdline, "%255s", option) == 1) {
            unsigned long ms;
            if (sscanf(option,"diamond.lk_ms=%lu",&ms)==1) fprintf(out,"LK loading and verification (ms): %lu\n",ms);
            if (sscanf(option,"diamond.lk_read_ms=%lu",&ms)==1) fprintf(out,"LK eMMC reads (ms): %lu\n",ms);
            if (sscanf(option,"diamond.lk_verify_ms=%lu",&ms)==1) fprintf(out,"LK SHA-1 (ms): %lu\n",ms);
            if (sscanf(option,"diamond.unpack_ms=%lu",&ms)==1 && ms) fprintf(out,"Kernel decompression (ms): %lu\n",ms);
            if (sscanf(option,"diamond.unpack_cache=%lu",&ms)==1) fprintf(out,"Decompressor MMU, D-cache and SMP enabled: %s\n",ms ? "yes" : "no");
        }
        if (cmdline) fclose(cmdline);
#endif
        field(out, "Online CPUs", "/sys/devices/system/cpu/online");
        field(out, "Present CPUs", "/sys/devices/system/cpu/present");
        field(out, "Uptime", "/proc/uptime");
#ifndef DIAMOND_DEBUG_PIXI7
        field(out, "Recovery", "/run/diamond-recovery-reason");
        field(out, "Settings volume", "/run/diamond-preferences-volume");
        field(out, "Settings storage error", "/run/diamond-preferences-error");
        field(out, "First dashboard frame (s)", "/first-dashboard-frame");
        field(out, "Dashboard renderer", "/run/diamond-dashboard-renderer");
        field(out, "Last GPU error", "/run/diamond-gpu-last-error");
        field(out, "Backlight brightness", "/sys/class/backlight/j36-backlight/brightness");
        field(out, "Backlight maximum", "/sys/class/backlight/j36-backlight/max_brightness");
        field(out, "CPU frequency (kHz)", "/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq");
        field(out, "Memory pressure", "/proc/pressure/memory");
        field(out, "I/O pressure", "/proc/pressure/io");
        FILE *mem = fopen("/proc/meminfo", "r");
        if (mem) {
            char line[128];
            while (fgets(line, sizeof line, mem)) {
                if (!strncmp(line,"MemAvailable:",13) || !strncmp(line,"SwapFree:",9)
                        || !strncmp(line,"Dirty:",6) || !strncmp(line,"Writeback:",10))
                    fputs(line,out);
            }
            fclose(mem);
        }
#endif
        struct statvfs space;
        if (app_storage && !statvfs(DEBUG_APPS,&space))
            fprintf(out,"App deployment space (MiB): %llu\n",(unsigned long long)space.f_bavail*space.f_frsize/1048576);
    }
    if (strcmp(command, "power")) {
#ifdef DIAMOND_DEBUG_PIXI7
        field(out, "USB mode", "/run/diamond-usb-mode-state");
        field(out, "USB debug error", "/run/diamond-usb-mode-error");
#else
        field(out, "Storage mode", "/storage-mode");
        field(out, "Storage error", "/storage-error");
        field(out, "USB debug error", "/run/diamond-debug-error");
        field(out, "Last USB display sample", "/run/j36/mirror.last");
        field(out, "Ethernet carrier", "/sys/class/net/eth0/carrier");
        field(out, "Ethernet link (Mbit/s)", "/sys/class/net/eth0/speed");
        field(out, "Ethernet duplex", "/sys/class/net/eth0/duplex");
        field(out, "Wi-Fi RX bytes", "/sys/class/net/wlan0/statistics/rx_bytes");
        field(out, "Wi-Fi TX bytes", "/sys/class/net/wlan0/statistics/tx_bytes");
        fprintf(out, "VIRTUA exported: %s\n", access("/storage-exported", F_OK) ? "no" : "yes");
#endif
        DIR *udcs = opendir("/sys/class/udc");
        if (udcs) {
            struct dirent *ent;
            while ((ent = readdir(udcs))) {
                if (ent->d_name[0] == '.') continue;
                const char *attrs[] = {"state", "current_speed", "maximum_speed", "function"};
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
#ifdef DIAMOND_DEBUG_PIXI7
        field(out, "Battery (%)", "/sys/class/power_supply/pm8916-battery/capacity");
        field(out, "Battery status", "/sys/class/power_supply/pm8916-battery/status");
        field(out, "Battery (uV)", "/sys/class/power_supply/pm8916-battery/voltage_now");
        field(out, "Charging policy", "/sys/class/power_supply/pm8916-battery/device/charging_policy");
        field(out, "Last non-debug power", "/run/diamond-previous-power");
        field(out, "USB online", "/sys/class/power_supply/pm8916-usb/online");
#else
        field(out, "Battery (%)", "/sys/class/power_supply/battery/capacity");
        field(out, "Battery status", "/sys/class/power_supply/battery/status");
        field(out, "Battery (uV)", "/sys/class/power_supply/battery/voltage_now");
        field(out, "Battery (uA)", "/sys/class/power_supply/battery/current_now");
        field(out, "Power source", "/sys/class/power_supply/usb/source_kind");
        field(out, "Charger input present", "/sys/class/power_supply/usb/charger_present");
        field(out, "OTG VBUS", "/sys/class/power_supply/usb/otg_vbus_present");
#endif
    }
    int length = ftell(out);
    fclose(out);
    return length;
}

static int send_all(int fd, const char *p, int n)
{
    while (n > 0) {
        struct pollfd pollfd = { .fd = fd, .events = POLLOUT };
        if (poll(&pollfd, 1, 2000) <= 0 || (pollfd.revents & (POLLHUP | POLLERR | POLLNVAL)) ||
            !(pollfd.revents & POLLOUT)) return -1;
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

#ifndef DIAMOND_DEBUG_PIXI7
static int send_video(int fd, uint8_t *data, size_t n)
{
    char header[DV_PREFIX];
    int len = snprintf(header,sizeof header,"MIXDBG/2 OK %zu\n",n);
    if (len <= 0 || len >= DV_PREFIX) return -1;
    memcpy(data-len,header,len);
    return send_all(fd,(const char *)data-len,(int)n+len);
}
#endif

/* Give one authenticated session to the same receiver used for Wi-Fi.
 * No command arguments or filesystem paths come from the host. */
static int receive_update(int fd)
{
#ifdef DIAMOND_DEBUG_PIXI7
    const char *board = "alcatel-pixi7";
#else
    const char *board = "j36-ultra";
#endif
#ifdef DIAMOND_BOX64
    const char *arch = "arm64";
#else
    const char *arch = "arm";
#endif
    if (access(UPDATE_CLIENT,X_OK)) return v2_reply(fd,"ERR","App updater unavailable");
    pid_t bridge = getpid();
    pid_t pid = fork();
    if (pid < 0) return v2_reply(fd,"ERR","Cannot start app updater");
    if (!pid) {
        /* A mode change kills this bridge. Do not leave its update reader
         * on ttyGS0 competing with the next connection's greeting. */
        if (prctl(PR_SET_PDEATHSIG,SIGTERM) || getppid()!=bridge ||
            dup2(fd,STDIN_FILENO) < 0 || dup2(fd,STDOUT_FILENO) < 0 ||
            v2_reply(fd,"OK","")) _exit(1);
        execl(UPDATE_CLIENT,"diamond-ota","receive",board,arch,(char *)NULL);
        _exit(1);
    }
    int status;
    while (waitpid(pid,&status,0) < 0) if (errno != EINTR) return -1;
    return WIFEXITED(status) && !WEXITSTATUS(status) ? 0 : -1;
}

static void serve(int fd, const struct debug_paths *paths, const struct trust_paths *trust)
{
    struct termios tty;
    if (tcgetattr(fd, &tty) < 0) return;
    cfmakeraw(&tty);
#ifdef DIAMOND_DEBUG_PIXI7
    tty.c_cflag |= CLOCAL;
#endif
    tty.c_cflag &= ~CRTSCTS;
    tty.c_iflag &= ~(IXOFF | IXANY);
    if (tcsetattr(fd, TCSANOW, &tty) < 0) return;
    char cmd[1024];
    size_t used = 0;
    struct pairing pair = { .consent.fd = -1 };
    struct package_upload package = {0};
#ifndef DIAMOND_DEBUG_PIXI7
    struct dv_capture *video = NULL;
    struct stream_pad pad = {.fd=-1};
    struct stream_output_worker output = {0};
#endif
    for (;;) {
        struct pollfd pfd = { .fd = fd, .events = POLLIN };
        int timeout = used ? 3000 : *package.path ? 120000 : -1;
#ifndef DIAMOND_DEBUG_PIXI7
        if (*paused.path) {
            time_t left=pause_until-resume_time();
            if (left<=0) discard_package(&paused);
            else if (timeout<0) timeout=(int)left*1000;
        }
        if (video && !used) timeout = 2000;
        if (pad.fd>=0) timeout = 500;
#endif
        int ready = poll(&pfd, 1, timeout);
        if (ready < 0 && errno == EINTR) continue;
#ifndef DIAMOND_DEBUG_PIXI7
        if (!ready && *paused.path && !used && !*package.path && !video)
            continue; /* Expire the idle generation at the top of the loop. */
        if (!ready && video && !used) {
            stream_pad_close(&pad);
            if (stream_drain(&output)) break;
            dv_capture_close(video);
            video = NULL;
            continue;
        }
#endif
        if (ready <= 0 || (pfd.revents & (POLLHUP | POLLERR | POLLNVAL)) || !(pfd.revents & POLLIN)) break;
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
        // A local revoke takes effect on the very next command, including
        // an already-open v2 transfer. Never keep a cached grant after it.
        if (pair.authorized && !still_paired(trust, pair.identity)) {
#ifdef DIAMOND_DEPLOY_LAN
            if (!strcmp(paused.owner,pair.identity)) discard_package(&paused);
#endif
            pairing_reset(&pair);
            discard_package(&package);
        }
#ifndef DIAMOND_DEBUG_PIXI7
        /* PAD2 begins after the first authenticated VIDEO-AV reply. Input
         * changes are one-way and may arrive while the previous frame is
         * still being encoded or waiting for space on the USB endpoint. */
        if (video && pair.authorized) {
            if (!strcmp(cmd,"MIXDBG/2 VIDEO-AV-PULL")) {
                if (stream_request(&output,video,fd,send_video)) break;
                continue;
            }
            if (!strcmp(cmd,"MIXDBG/2 VIDEO-INPUT")) {
                stream_pad_close(&pad);
                continue;
            }
            const char input[] = "MIXDBG/2 VIDEO-INPUT ";
            if (!strncmp(cmd,input,sizeof input-1)) {
                uint8_t state[8];
                if (!stream_pad_decode(cmd+sizeof input-1,state) &&
                    !stream_pad_apply(&pad,state)) continue;
                stream_pad_close(&pad);
                if (stream_drain(&output) || v2_reply(fd,"ERR","Stream controller unavailable")) break;
                continue;
            }
        }
        if (stream_drain(&output)) break;
        /* Pull exactly one frame per authenticated command. A new greeting,
         * revocation, other operation or idle host drops the previous image. */
        int audio=!strncmp(cmd,"MIXDBG/2 VIDEO-AV",17);
        const char *next=audio ? "MIXDBG/2 VIDEO-AV-NEXT" : "MIXDBG/2 VIDEO-NEXT";
        size_t prefix=strlen(next);
        int with_pad=!strncmp(cmd,next,prefix) && cmd[prefix]==' ';
        int next_frame=with_pad || !strcmp(cmd,next);
        if (!with_pad || !pair.authorized) stream_pad_close(&pad);
        if (video && (!pair.authorized || !next_frame)) {
            dv_capture_close(video);
            video = NULL;
        }
#endif
        if (!strncmp(cmd, "MIXDBG/2 ", 9)) {
            if (!pair.authorized) {
                if (v2_reply(fd,"ERR","Pair this computer with the handheld first")) break;
#ifndef DIAMOND_DEBUG_PIXI7
            } else if (paths && !strncmp(cmd+9,"RBEGIN ",7)) {
                if (resume_package(fd,&package,paths->apps,pair.identity,cmd+16)) break;
            } else if (paths && (next_frame || !strcmp(cmd+9, "VIDEO") || !strcmp(cmd+9, "VIDEO-AV"))) {
                discard_package(&package);
                uint8_t state[8];
                if (with_pad && (!video || stream_pad_decode(cmd+prefix+1,state) ||
                                 stream_pad_apply(&pad,state))) {
                    stream_pad_close(&pad);
                    if (v2_reply(fd,"ERR","Stream controller unavailable")) break;
                    continue;
                }
                if (!video) video = dv_capture_open("/dev/fb0");
                if (!video) {
                    if (v2_reply(fd, "ERR", "640x480 panel unavailable")) break;
                    continue;
                }
                uint8_t *data;
                size_t n=dv_capture_pull(video,audio,&data);
                if (send_video(fd,data,n)) break;
#endif
            } else if (paths && !strcmp(cmd+9,"CTW")) {
                discard_package(&package);
                if (receive_update(fd)) break;
            } else if (paths ? transfer(fd, cmd+9, paths, &package) : v2_reply(fd,"ERR",DEBUG_OFFLINE)) break;
        } else if (!strncmp(cmd, "MIXDBG/1 ", 9)) {
            char *command = cmd+9;
#ifdef DIAMOND_DEPLOY_LAN
            if (pair.authorized && !strcmp(command,"unpair")) {
                if (!strcmp(paused.owner,pair.identity)) discard_package(&paused);
                discard_package(&package);
            }
#endif
            if (!strcmp(command,"hello") || !strcmp(command,"challenge")) {
#ifdef DIAMOND_DEPLOY_LAN
                suspend_package(&package);
#else
                discard_package(&package);
#endif
                pairing_reset(&pair);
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
#ifndef DIAMOND_DEBUG_PIXI7
    stream_pad_close(&pad);
    stream_drain(&output);
    dv_capture_close(video);
    suspend_package(&package);
#else
    discard_package(&package);
#endif
    pairing_reset(&pair);
}

#ifdef DIAMOND_DEBUG_PIXI7
static int pixi_app_store(void)
{
    struct statfs info;
    struct stat st;
    return !lstat(DEBUG_ROOT,&st) && S_ISDIR(st.st_mode) && st.st_uid==0 &&
        !(st.st_mode&0077) && !statfs(DEBUG_ROOT,&info) && info.f_type==EXT4_SUPER_MAGIC &&
        !access("/run/diamond-usb-debug/persistent",F_OK);
}
#else
#include "ctw.h"
#endif

#ifdef DIAMOND_CTW_BOOT
#ifdef DIAMOND_DEBUG_PIXI7
#include "update-key.h"
#define CTW_BOARD 1
#ifdef DIAMOND_BOX64
#define CTW_ARCH 64
#else
#define CTW_ARCH 32
#endif
#else
#define CTW_BOARD 2
#define CTW_ARCH 32
#endif
#include "../../common/ctw-boot.h"
#endif

int main(int argc, char **argv)
{
#ifdef DIAMOND_CTW_BOOT
#ifdef DIAMOND_DEBUG_PIXI7
    if (argc == 2 && !strcmp(argv[1],"--ctw-scan")) return ctw_scan(NULL,NULL);
    if (argc == 3 && !strcmp(argv[1],"--ctw-current")) {
        int fd = open(argv[2],O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
        uint64_t version = 0;
        unsigned char pending[8];
        if (fd < 0 || ctw3_io(fd,pending,sizeof pending,512,0) ||
            !memcmp(pending,"DMPEND03",8) || ctw3_installed(fd,CTW_ARCH,&version)<0) return 1;
        close(fd);
        printf("%llu\n",(unsigned long long)version);
        return 0;
    }
#else
    if (argc == 4 && !strcmp(argv[1],"--ctw-scan")) return ctw_scan(argv[2],argv[3]);
    // Legacy combined payloads lack independent anti-rollback versions.
    if (argc >= 2 && !strcmp(argv[1],"--ctw-install") && !access("/etc/diamond-ctw-version", F_OK)) return 1;
#endif
#endif
    const struct debug_paths paths = { DEBUG_FILES, DEBUG_APPS, DEBUG_LAUNCH };
#ifdef DIAMOND_DEBUG_PIXI7
    /* The mode owner passes the port allocated to the separate ACM function.
     * ttyGS0 is permanently reserved for the independent boot console. */
    if (argc != 2 || strlen(argv[1]) != 6 || strncmp(argv[1],"ttyGS",5) ||
        argv[1][5]<'1' || argv[1][5]>'7') return 2;
    char tty_path[12];
    snprintf(tty_path,sizeof tty_path,"/dev/%s",argv[1]);
    int flash = !pixi_app_store();
    const struct trust_paths trust = { DEBUG_ROOT "/paired-hosts", "/run/diamond-usb-debug/paired-hosts",
        "/run/diamond-usb-debug/persistent", DEBUG_LAUNCH };
#else
    const char *tty_path = "/dev/ttyGS0";
    if (argc >= 2 && !strncmp(argv[1],"--ctw-",6)) return update_command(argc,argv);
    const struct trust_paths trust = { "/run/diamond-userdata/diamond/paired-hosts", "/run/j36/paired-hosts",
        "/run/diamond-preferences-ready", DEBUG_LAUNCH };
    int flash = argc == 2 && !strcmp(argv[1], "--flash");
    if (argc != 1 && !flash) return 2;
#endif
    if (!flash) {
        int files = directory_at(AT_FDCWD, paths.files, 0);
        if (files < 0) flash = 1;
        else {
#ifdef DIAMOND_DEBUG_PIXI7
            /* The dashboard does not share this store with the app UID. */
            struct stat st;
            if (fstat(files,&st) || st.st_uid || (st.st_mode&0022)) flash=1;
#else
            if (fchown(files, 0, 65534) || fchmod(files, 02770)) perror("Debug exchange directory");
#endif
            close(files);
        }
        int apps = directory_at(AT_FDCWD, paths.apps, 0);
        if (apps < 0) flash = 1;
        else {
#ifdef DIAMOND_DEBUG_PIXI7
            struct stat st;
            if (fstat(apps,&st) || st.st_uid || (st.st_mode&0022)) return 1;
#endif
            if (flock(apps, LOCK_EX|LOCK_NB)) { perror("Debug app store in use"); return 1; }
            if (fchown(apps, 0, 0) || fchmod(apps, 0755)) perror("Debug apps directory");
            DIR *entries=fdopendir(dup(apps));
            if (entries) {
                struct dirent *e;
                while ((e=readdir(entries))) {
                    if (!strncmp(e->d_name,".mixdbg-pkg-",12)) remove_app_at(apps,e->d_name);
                    if (!strncmp(e->d_name,".mixdbg-old-",12) && recover_app(apps,e->d_name)) return 1;
                }
                closedir(entries);
            }
        }
    }
    for (;;) {
#ifdef DIAMOND_DEPLOY_LAN
        if (*paused.path && resume_time()>=pause_until) discard_package(&paused);
#endif
        int fd = open(tty_path, O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
        if (fd >= 0) {
#ifdef DIAMOND_DEBUG_PIXI7
            if (isatty(fd) && !ioctl(fd,TIOCEXCL))
#endif
                serve(fd, flash ? NULL : &paths,&trust);
            close(fd);
        }
        usleep(200000);
    }
}
