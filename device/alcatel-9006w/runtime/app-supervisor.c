// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Alcatel application lifecycle. The dashboard retains the physical display.
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <dirent.h>
#include <elf.h>
#include <linux/magic.h>
#include "../../common/launcher-restrictions.h"
#include <sys/vfs.h>
#include <errno.h>
#include <fcntl.h>
#include <ftw.h>
#include <grp.h>
#include <limits.h>
#include <poll.h>
#include <sched.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "../../common/xbox-credentials.h"
#include "../../common/neogeo.h"
#include "../../common/books.h"
#include "j13-sd.h"
#include "../../common/camera-device.h"
#include "../../common/debug-apk.h"
#include "../../common/debug-windows.h"
#include "../../common/app-startup.h"
#define DIAMOND_DEBUG_PIXI7 1
#include "../../j36-ultra/tools/debug-app.h"
#include "../../j36-ultra/tools/debug-windows-view.h"

#ifndef DIAMOND_RUNTIME_ROOT
#define DIAMOND_RUNTIME_ROOT "/opt/diamond/runtime"
#endif
#define RUNTIME DIAMOND_RUNTIME_ROOT
#ifdef DIAMOND_BOX64
#include <sys/ioctl.h>
#define ROOT RUNTIME
#include "../../j36-ultra/tools/wine32-runtime.h"
#undef ROOT
#endif
#define SESSION "/run/diamond-app/session"
#define APP_UID 65534
#define NATIVE_UID 1000
#define POLKIT_UID 103
#define XVFB_LOG "/run/diagnostics/xvfb.log"
#define INPUT_LOG "/run/diagnostics/app-input.log"
#define BUS_LOG "/run/diagnostics/app-session-bus.log"
#define SESSION_BUS_ADDRESS "unix:path=/tmp/session-bus"

static volatile sig_atomic_t stop_requested;
static pid_t outer_pid;
static const char *app_id;
static unsigned app_slot;
static char guest_entry[PATH_MAX];
static bool unified;
static int windows_lease = -1; /* Held until this supervisor exits. */
static bool catalog_app(void) {
    return app_id && (!strcmp(app_id,"android") || !strcmp(app_id,"box86") || !strcmp(app_id,"virtua"));
}
// A managed collection has its own X server. Its guests get separate slots.
static bool catalog_only(void) {
    return app_slot && catalog_app() && !*guest_entry;
}
static unsigned width, height;
static char selected[PATH_MAX], selected_name[NAME_MAX + 1];
static int selected_fd = -1;
static bool gamepad;
static const char *debug_id;
static char **debug_args;
static int debug_package=-1, debug_program=-1;
static char debug_entry[1024], debug_source[PATH_MAX];
static enum debug_app_kind debug_kind;
static bool debug_install_only;
#define DEBUG_TARGET "/tmp/debug-package"
#define DEBUG_EXCHANGE "/tmp/bridge-files"
static bool debug_exchange;

static bool root_entry(int fd, bool directory_entry) {
    struct stat st;
    return !fstat(fd,&st) && (directory_entry ? S_ISDIR(st.st_mode) : S_ISREG(st.st_mode)) &&
        st.st_uid==0 && !(st.st_mode&(S_ISUID|S_ISGID|0022));
}
static int debug_prepare(void) {
    if (access("/run/diamond-usb-debug/persistent",F_OK)) return -1;
    int apps=open(DEBUG_APPS,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (apps<0) return -1;
    struct statfs volume;
    if (!root_entry(apps,true)||fstatfs(apps,&volume)||volume.f_type!=EXT4_SUPER_MAGIC) {
        close(apps); errno=EPERM; return -1;
    }
    debug_package=openat(apps,debug_id,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    close(apps);
    if (debug_package<0 || flock(debug_package,LOCK_SH|LOCK_NB)) return -1;
    bool dir=root_entry(debug_package,true);
    if ((!dir&&!root_entry(debug_package,false)) ||
        (debug_kind=debug_package_kind(debug_package))==DEBUG_APP_INVALID ||
        (debug_program=installed_executable(debug_package,debug_entry,sizeof debug_entry))<0 ||
        !root_entry(debug_program,false)) {errno=ENOEXEC;return -1;}
    debug_install_only=debug_kind==DEBUG_APP_APK && debug_args[0] && !debug_args[1] &&
        !strcmp(debug_args[0],DIAMOND_DEBUG_APK_INSTALL_ONLY);
    if (debug_kind==DEBUG_APP_APK) {
        if ((debug_args[0]&&!debug_install_only) || diamond_debug_apk_check(debug_program,debug_entry) ||
            diamond_debug_apk_available(RUNTIME)) {errno=ENOEXEC;return -1;}
    } else if (debug_kind==DEBUG_APP_WINDOWS) {
        if (!dir || !strchr(debug_entry,'.') || diamond_debug_windows_pe32(debug_program)) return -1;
        int tile=windows_lease_for_id(debug_id,debug_package);
        if (tile<0) return -1;
        close(debug_package);
        debug_package=tile;
    } else {
#ifdef DIAMOND_BOX64
        if (debug_native_arm64(debug_program))
            return diamond_debug_guest_source(debug_package, debug_source);
#endif
        Elf32_Ehdr elf;
        if (pread(debug_program,&elf,sizeof elf,0)!=sizeof elf || memcmp(elf.e_ident,ELFMAG,SELFMAG) ||
            elf.e_ident[EI_CLASS]!=ELFCLASS32||elf.e_ident[EI_DATA]!=ELFDATA2LSB||
            elf.e_machine!=EM_ARM||(elf.e_type!=ET_EXEC&&elf.e_type!=ET_DYN)||!elf.e_entry) {
            errno=ENOEXEC;return -1;
        }
    }
    return diamond_debug_guest_source(debug_kind==DEBUG_APP_APK?debug_program:debug_package,debug_source);
}

static bool xbox_credentials;
static int control_fd = -1;
static void control_poll(void);
static char display_name[16] = ":0";
static char failure[256];
static bool session_owned;
static bool bus_started;

static void fail_message(const char *format, ...) {
    va_list arguments;
    va_start(arguments, format);
    vsnprintf(failure, sizeof failure, format, arguments);
    va_end(arguments);
    fprintf(stderr, "diamond-app: %s\n", failure);
}

static void kmsg_fragment(int fd, const char *label, const unsigned char *bytes, size_t count) {
    char line[800];
    int prefix = snprintf(line, sizeof line, "<6>diamond-app pid=%ld %s: ", (long)outer_pid, label);
    size_t used = prefix > 0 ? (size_t)prefix : 0;
    if (used >= sizeof line - 1) return;
    for (size_t i = 0; i < count && i < 160 && used + 5 < sizeof line; i++) {
        unsigned char value = bytes[i];
        if (value >= 32 && value <= 126 && value != '\\') line[used++] = (char)value;
        else if (value == '\\') { line[used++] = '\\'; line[used++] = '\\'; }
        else used += (size_t)snprintf(line + used, sizeof line - used, "\\x%02x", value);
    }
    line[used++] = '\n';
    ssize_t result = write(fd, line, used);
    (void)result; // Existing kernel rate limiting and persistence remain authoritative.
}

static void persist_log_tail(int kmsg, const char *path, const char *label, size_t limit) {
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    struct stat st;
    unsigned char bytes[480];
    if (fd < 0) return;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != 0 || st.st_size < 0) { close(fd); return; }
    if (limit > sizeof bytes) limit = sizeof bytes;
    off_t offset = st.st_size > (off_t)limit ? st.st_size - (off_t)limit : 0;
    ssize_t count = pread(fd, bytes, limit, offset);
    close(fd);
    if (count <= 0) return;
    for (size_t at = 0; at < (size_t)count; at += 160) {
        size_t remaining = (size_t)count - at;
        kmsg_fragment(kmsg, label, bytes + at, remaining < 160 ? remaining : 160);
    }
}

static void save_failure(bool had_display, bool had_input) {
    if (!failure[0]) return;
    int marker = session_owned ? open(SESSION "/error", O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC | O_NOFOLLOW, 0600) : -1;
    if (marker >= 0) {
        dprintf(marker, "%ld\n%s\n", (long)outer_pid, failure);
        close(marker);
    }
    fflush(stderr);
    int fd = open("/dev/kmsg", O_WRONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return;
    struct stat st;
    if (fstat(fd, &st) || !S_ISCHR(st.st_mode) || major(st.st_rdev) != 1 || minor(st.st_rdev) != 11) { close(fd); return; }
    // At most ten escaped records per failed launch, on one description.
    // This catches post-startup failures without a continuous logging loop.
    kmsg_fragment(fd, "launch failed", (const unsigned char *)failure, strlen(failure));
    if (had_display) persist_log_tail(fd, XVFB_LOG, "Xvfb stderr tail", 480);
    if (had_input) persist_log_tail(fd, INPUT_LOG, "input stderr tail", 320);
    if (bus_started) persist_log_tail(fd, BUS_LOG, "session bus stderr tail", 320);
    persist_log_tail(fd, "/run/diagnostics/apps-runtime.log", "app stderr tail", 320);
    close(fd);
}

static void signal_stop(int sig) { (void)sig; stop_requested = 1; }
static uint64_t now_ms(void) {
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000 + (uint64_t)ts.tv_nsec / 1000000;
}

// Wine and installers may call setsid(). The process-group signal alone
// misses those helpers and a single survivor pins the private SD mounts.
// This supervisor is single-threaded and is the session's child subreaper.
// Only signal its own children, including newly adopted orphans. An
// unreaped child keeps its PID until the next waitpid below.
static void signal_adopted(int sig) {
    DIR *proc=opendir("/proc");
    if (!proc) return;
    struct dirent *entry;
    while ((entry=readdir(proc))) {
        char *end, path[64], line[1024];
        long pid=strtol(entry->d_name,&end,10);
        if (*end || pid<=1 || pid>INT_MAX || pid==outer_pid) continue;
        snprintf(path,sizeof path,"/proc/%ld/stat",pid);
        FILE *file=fopen(path,"re");
        if (!file) continue;
        size_t n=fread(line,1,sizeof line-1,file);
        fclose(file);
        line[n]=0;
        char *name_end=strrchr(line,')');
        long parent;
        if (!name_end || sscanf(name_end+1," %*c %ld",&parent)!=1 || parent!=outer_pid) continue;
        siginfo_t info={0};
        if (!waitid(P_PID,(id_t)pid,&info,WEXITED|WNOHANG|WNOWAIT) && !info.si_pid)
            kill((pid_t)pid,sig);
    }
    closedir(proc);
}

static void stop_children(void) {
    // Keep the supervisor (and its profile lease) alive through the last
    // wait. Killing the entire group with SIGKILL would also kill us.
    kill(-outer_pid,SIGTERM);
    uint64_t started=now_ms(), next_scan=started+100;
    for (;;) {
        int ignored;
        pid_t done=waitpid(-1,&ignored,WNOHANG);
        if (done<0 && errno==ECHILD) return;
        uint64_t now=now_ms();
        if (now>=started+3500) {
            fprintf(stderr,"diamond-app: child-cleanup-timeout\n");
            return;
        }
        if (now>=next_scan) {
            signal_adopted(now>=started+1500 ? SIGKILL : SIGTERM);
            next_scan=now+150;
        }
        if (done==0) usleep(20000);
    }
}
static int directory(const char *path, mode_t mode, uid_t uid) {
    struct stat st;
    if (mkdir(path, mode) < 0 && errno != EEXIST) return -1;
    if (lstat(path, &st) || !S_ISDIR(st.st_mode) || st.st_uid != uid) {
        errno = EPERM; return -1;
    }
    return chmod(path, mode);
}
static int new_directory(const char *path, mode_t mode, uid_t uid) {
    if (mkdir(path, mode) || chown(path, uid, uid) || chmod(path, mode)) return -1;
    return 0;
}
static int remove_entry(const char *path, const struct stat *st, int kind, struct FTW *walk) {
    (void)st; (void)kind; (void)walk; return remove(path);
}
static int bind_mount(const char *source, const char *destination, bool readonly) {
    if (mount(source, destination, NULL, MS_BIND | MS_REC, NULL)) return -1;
    if (readonly && mount(NULL, destination, NULL,
                         MS_BIND | MS_REMOUNT | MS_RDONLY | MS_NOSUID | MS_NODEV, NULL)) return -1;
    return 0;
}
static int regular(const char *path, mode_t mode) {
    int fd = open(path, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC | O_NOFOLLOW, mode);
    if (fd < 0) return -1;
    return close(fd);
}
static int private_basic_device(const char *name, unsigned expected_major, unsigned expected_minor) {
    char source[64], target[PATH_MAX];
    struct stat node;
    snprintf(source, sizeof source, "/dev/%s", name);
    snprintf(target, sizeof target, RUNTIME "/dev/%s", name);
    if (lstat(source, &node)) return -1;
    if (!S_ISCHR(node.st_mode) || major(node.st_rdev) != expected_major ||
        minor(node.st_rdev) != expected_minor) { errno = ENODEV; return -1; }
    // mdev scans may reset the host inode to root:root 0660. Binding that
    // inode defeats a 0666 placeholder and makes dbus-daemon's mandatory
    // /dev/null open fail after dropping uid. Give this private /dev its own
    // verified basic nodes; later host scans cannot change their permissions.
    return mknod(target, S_IFCHR | 0666, node.st_rdev) || chown(target, 0, 0) ||
           chmod(target, 0666) ? -1 : 0;
}
// Expose only a render node in the private /dev. The dashboard keeps DRM
// master and its scanout device. Never pass a card/control node to a guest.
static char render_node[64];
static void prepare_render_node(uid_t uid) {
    if (access("/run/diamond-gpu-firmware-ready",F_OK) ||
        !access("/run/diamond-data/system/diagnostic-gpu-off",F_OK)) return;
    for (unsigned i=128; i<192; ++i) {
        char path[128], driver[PATH_MAX], target[PATH_MAX];
        snprintf(path,sizeof path,"/sys/class/drm/renderD%u/device/driver",i);
        ssize_t n=readlink(path,driver,sizeof driver-1);
        if (n<=0) continue;
        driver[n]=0;
        const char *leaf=strrchr(driver,'/');
        if (!leaf || (strcmp(leaf,"/msm") && strcmp(leaf,"/msm_drm") && strcmp(leaf,"/lima"))) continue;
        snprintf(path,sizeof path,"/dev/dri/renderD%u",i);
        struct stat st;
        if (lstat(path,&st) || !S_ISCHR(st.st_mode) || major(st.st_rdev)!=226 || minor(st.st_rdev)!=i) continue;
        snprintf(target,sizeof target,RUNTIME "%s",path);
        if (new_directory(RUNTIME "/dev/dri",0755,0) || mknod(target,S_IFCHR|0600,st.st_rdev) ||
            chown(target,uid,uid) || chmod(target,0600)) return;
        snprintf(render_node,sizeof render_node,"/dev/dri/renderD%u",i);
        return;
    }
}

// Android GLES stacks expose a services device instead of a DRM render
// node. Use only the verified boot driver and the read-only runtime bridge.
// Do not expose the framebuffer, card nodes or the rest of /system.
static bool windows_gles;

static int private_gpu_node(const char *name, dev_t device) {
    char target[PATH_MAX];
    snprintf(target,sizeof target,RUNTIME "/dev/%s",name);
    if (mknod(target,S_IFCHR|0600,device) || chown(target,APP_UID,APP_UID)) return -1;
    return chmod(target,0600);
}

// Device owners differ between devtmpfs, mdev and Android. Take the
// identity of each optional allocator/sync device from the kernel. These
// are the only misc devices used by the stock SGX gralloc implementation.
static int sgx_misc_node(const char *name) {
    char path[PATH_MAX];
    snprintf(path,sizeof path,"/sys/class/misc/%s/dev",name);
    FILE *file=fopen(path,"re");
    if (!file) return errno==ENOENT ? 0 : -1;
    unsigned ma,mi;
    int fields=fscanf(file,"%u:%u",&ma,&mi);
    fclose(file);
    if (fields!=2 || ma!=10 || mi>255) return -1;
    return private_gpu_node(name,makedev(ma,mi));
}

static void prepare_windows_gles(void) {
    char driver[16]={0};
    FILE *ready=fopen("/run/diamond-gpu-firmware-ready","re");
    if (!ready) return;
    bool sgx=fgets(driver,sizeof driver,ready) && !strncmp(driver,"sgx",3);
    fclose(ready);
    if (!sgx || !access("/run/diamond-data/system/diagnostic-gpu-off",F_OK)) return;
    const char *bridge=RUNTIME "/opt/diamond-apk/share/apk-starter/apk_starter/gles";
    if (access(bridge,X_OK)) bridge=RUNTIME "/usr/lib/diamond-gles";
    struct stat st;
    if (lstat(bridge,&st) || !S_ISDIR(st.st_mode) || st.st_uid || (st.st_mode&0022)) return;
    const char *dirs[]={"gl","driver","driver/system","driver/system/lib",
                        "driver/system/vendor","driver/system/vendor/lib"};
    for (unsigned i=0;i<sizeof dirs/sizeof *dirs;++i) {
        char path[PATH_MAX];
        snprintf(path,sizeof path,RUNTIME "/volumes/%s",dirs[i]);
        if (new_directory(path,0755,0)) return;
    }
    if (bind_mount(bridge,RUNTIME "/volumes/gl",true) ||
        bind_mount("/run/diamond-gles/driver/lib",RUNTIME "/volumes/driver/system/lib",true) ||
        bind_mount("/run/diamond-gles/driver/vendor/lib",RUNTIME "/volumes/driver/system/vendor/lib",true)) return;
    if (lstat("/dev/pvrsrvkm",&st) || !S_ISCHR(st.st_mode) || st.st_uid ||
        private_gpu_node("pvrsrvkm",st.st_rdev) ||
        sgx_misc_node("ion") || sgx_misc_node("nvhost-ctrl")) {
        fprintf(stderr,"diamond-windows: gpu-device\n");
        return;
    }
    windows_gles=true;
}

// Probe as the unprivileged application, after Xvfb is accepting clients.
// The existing EGL helper checks both the selected DRM node and GLX scanout.
static bool gl_probe(const char *arg,char *reply,size_t size) {
    int pipefd[2];
    if (pipe2(pipefd,O_CLOEXEC)) return false;
    pid_t pid=fork();
    if (pid==0) {
        alarm(12);
        if (dup2(pipefd[1],STDOUT_FILENO)<0) _exit(126);
        if (!arg) execl("/volumes/gl/check","check",(char*)NULL);
        else execl("/usr/bin/diamond-gl-device","diamond-gl-device",arg,(char*)NULL);
        _exit(127);
    }
    close(pipefd[1]);
    ssize_t n;
    do {n=read(pipefd[0],reply,size-1);} while(n<0 && errno==EINTR);
    close(pipefd[0]);
    if (pid<0) return false;
    int status;
    while (waitpid(pid,&status,0)<0) if (errno!=EINTR) return false;
    if (n<0 || !WIFEXITED(status) || WEXITSTATUS(status)) {
        if (!arg) {
            const char *stage="gpu-probe-failed";
            if (WIFEXITED(status)) switch (WEXITSTATUS(status)) {
                case 1: stage="gpu-initialize"; break;
                case 2: stage="gpu-config"; break;
                case 3: stage="gpu-context"; break;
                case 4: stage="gpu-renderer"; break;
                case 5: stage="gpu-pixel"; break;
                case 127: stage="gpu-loader"; break;
            }
            fprintf(stderr,"diamond-windows: %s\n",stage);
        }
        return false;
    }
    reply[n]=0;
    return true;
}

static void app_graphics(void) {
    char which[32],reply[32];
    if (!strcmp(app_id,"box86")) setenv("DIAMOND_REQUIRE_GPU","1",1);
    if (windows_gles) {
        setenv("HYBRIS_ANDROID_SDK_VERSION","19",1);
        if (gl_probe(NULL,which,sizeof which) && !strcmp(which,"sgx\n")) {
            setenv("DIAMOND_WINDOWS_GLES","1",1);
            setenv("GSK_RENDERER","cairo",1);
            fprintf(stderr,"diamond-windows: gpu-sgx\n");
            return;
        }
    }
    if (*render_node && gl_probe(render_node,which,sizeof which) &&
        !strncmp(which,"egl",3) && which[3]>='0' && which[3]<='9') {
        size_t end=3+strspn(which+3,"0123456789");
        if (!strcmp(which+end,"\n")) {
            which[end]=0;
            setenv("VGL_DISPLAY",which,1);
            setenv("VGL_COMPRESS","proxy",1);
            setenv("VGL_READBACK","sync",1);
            setenv("VGL_PROBEGLX","0",1);
            setenv("VGL_EGLLIB","/usr/lib/arm-linux-gnueabihf/libEGL.so.1",1);
            setenv("VGL_GLLIB","/usr/lib/arm-linux-gnueabihf/libGL.so.1",1);
            setenv("LD_PRELOAD","/usr/lib/arm-linux-gnueabihf/libdlfaker.so:/usr/lib/arm-linux-gnueabihf/libvglfaker.so",1);
            if (gl_probe("--present",reply,sizeof reply)) {
                setenv("GDK_DISABLE","vulkan,egl",1);
                if (!strcmp(app_id,"android") || (debug_id && debug_kind==DEBUG_APP_APK))
                    setenv("GSK_RENDERER","gl",1);
                if (!strcmp(app_id,"box86")) {
                    setenv("DIAMOND_WINDOWS_EGL","1",1);
                    fprintf(stderr,"diamond-windows: gpu-egl\n");
                }
                return;
            }
            unsetenv("LD_PRELOAD");
            unsetenv("VGL_DISPLAY");
        }
    }
    fprintf(stderr,"diamond-app: %s using X11 fallback (%s)\n",app_id,
            *render_node ? "hardware presentation unavailable" : "no supported render node");
    // Avoid starting a software Vulkan/GL compositor for GTK launchers.
    setenv("GSK_RENDERER","cairo",1);
}
static bool number(const char *text, unsigned *value) {
    char *end; errno = 0;
    if (!*text || *text == '-' || *text == '+') return false;
    unsigned long n = strtoul(text, &end, 10);
    if (errno || *end || n > 4096) return false;
    *value = (unsigned)n; return true;
}
static bool supported_app(const char *id) {
    return !strcmp(id, "xbox") || !strcmp(id, "media") ||
           !strcmp(id, "games") || !strcmp(id, "virtua") || !strcmp(id, "android") || !strcmp(id, "box86") || !strcmp(id, "phone") || !strcmp(id, "network") || !strcmp(id, "alice") || !strcmp(id,"camera") || !strcmp(id,"neogeo") || !strcmp(id,"books");
}
static bool storage_ready(const char *path, uid_t owner) {
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return false;
    struct stat st;
    char state[16];
    bool valid = !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_uid == owner &&
                 !(st.st_mode & 0022) && (st.st_size == 4 || st.st_size == 5);
    ssize_t length = valid ? read(fd, state, sizeof state) : -1;
    close(fd);
    return (length == 4 && !memcmp(state, "ram\n", 4)) ||
           (length == 5 && !memcmp(state, "emmc\n", 5));
}
static const char *neogeo_game;
// A native SD service can keep an ext4 profile available while its
// public image belongs to USB. Do not bypass the raw-card lease for
// a FAT/exFAT device, a different mount or a private mount made on demand.
static bool managed_profiles;
static int native_profile_card(void) {
    int card=diamond_sd_mounted_root();
    if (card<0) return -1;
    struct stat st,base;
    if (!fstat(card,&st) && !lstat("/storage/.diamond-card",&base) &&
        S_ISDIR(base.st_mode) && st.st_dev==base.st_dev && st.st_ino==base.st_ino)
        return card;
    close(card);
    errno=ENODEV;
    return -1;
}
static int managed_collection(bool native) {
    const struct diamond_sd_profile profiles[]=DIAMOND_COLLECTION_PROFILES(RUNTIME);
    const struct diamond_sd_profile sd[]=DIAMOND_COLLECTION_INBOXES(RUNTIME,"SD");
    const struct diamond_sd_profile fat[]=DIAMOND_COLLECTION_INBOXES(RUNTIME,"DIAMOND");
    int card=native ? native_profile_card() : j13_card_root();
    if (card<0) return -1;
    int result=0;
    for (size_t i=0; !result && i<3; ++i) {
        result=diamond_bind_sd_profile(card,profiles[i].target,APP_UID,profiles[i].name);
        if (!result && native) result=diamond_bind_inbox(card,sd[i].target,sd[i].name,true);
    }
    if (!result && native)
        result=new_directory(fat[0].target,0755,0) || new_directory(fat[2].target,0755,0);
    if (!result) result=diamond_bind_fat_inboxes(card,SESSION "/fat",native ? fat : sd,3,native,false);
    close(card);
    return result;
}
static int managed_profile(const struct diamond_sd_profile *profile,
                           const struct diamond_sd_profile *inbox,bool native) {
    int card=native ? native_profile_card() : j13_card_root();
    if (card<0) return -1;
    int result=diamond_bind_sd_profile(card,profile->target,APP_UID,profile->name);
    struct diamond_sd_profile public=*inbox;
    if (!result && native) {
        // Native volumes have an ext4 inbox in addition to public FAT.
        public.target=!strcmp(inbox->name,"windows") ? RUNTIME DIAMOND_WIN_PUBLIC : RUNTIME "/tmp/DIAMOND";
        result=diamond_bind_inbox(card,inbox->target,inbox->name,true) ||
               new_directory(public.target,0755,0);
    }
    // A parked collection must not keep the FAT writer away from its
    // installer. An older single-session launcher still needs that lease.
    bool program = !app_slot || *guest_entry;
    if (!result) result=diamond_bind_fat_inbox(card,SESSION "/fat",&public,native,program);
    close(card);
    return result;
}
static bool card_access;
static bool neogeo_sd_ready;
static bool books_app(void) { return !strcmp(app_id,"books"); }
static bool neogeo_app(void) { return !strcmp(app_id,"neogeo"); }
static bool camera_sd_ready;
static bool camera_app(void) { return !strcmp(app_id,"camera"); }
static bool native_app(void) { return !strcmp(app_id, "phone") || !strcmp(app_id, "network") || !strcmp(app_id, "alice"); }
static const char *service_binary(const char *name) {
    static const char *const services[][2] = {
        {"dbus-daemon", "/usr/bin/dbus-daemon"}, {"dbus-uuidgen", "/usr/bin/dbus-uuidgen"},
        {"dbus-send", "/usr/bin/dbus-send"}, {"polkitd", "/usr/lib/polkit-1/polkitd"},
        {"systemd-udevd", "/usr/lib/systemd/systemd-udevd"}, {"udevadm", "/usr/bin/udevadm"},
        {"ModemManager", "/usr/sbin/ModemManager"}, {"mmcli", "/usr/bin/mmcli"},
        {"diamond-sim-prepare", "/usr/bin/python3"},
        {"diamond-diagnostics", "/usr/bin/python3"},
        {"wpa_supplicant", "/usr/sbin/wpa_supplicant"}, {"wpa_cli", "/usr/sbin/wpa_cli"},
        {"iw", "/usr/sbin/iw"}, {"ip", "/usr/sbin/ip"},
        {"amixer", "/usr/bin/amixer"}, {"diamond-audio", "/usr/bin/python3"},
        {"dhcpcd", "/usr/sbin/dhcpcd"}, {"chronyd", "/usr/sbin/chronyd"}, {"jitterentropy-rngd", "/usr/sbin/jitterentropy-rngd"}, {"diamond-services", "/usr/bin/python3"},
        {"qrtr-lookup", "/usr/bin/qrtr-lookup"}, {"rmtfs", "/usr/bin/rmtfs"},
    };
    for (unsigned i = 0; i < sizeof services / sizeof services[0]; i++)
        if (!strcmp(name, services[i][0])) return services[i][1];
    return NULL;
}
static bool audio_arguments(int argc, char **argv) {
    if (argc == 1) {
        const char *name = argv[0];
        return !strcmp(name, "start") || !strcmp(name, "up") || !strcmp(name, "down") ||
               !strcmp(name, "mute") || !strcmp(name, "status") || !strcmp(name, "watch");
    }
    if (argc != 2 || strcmp(argv[0], "set")) return false;
    const char *p = argv[1];
    if (!p[0] || strlen(p) > 2) return false;
    unsigned value = 0;
    for (; *p; p++) {
        if (*p < '0' || *p > '9') return false;
        value = value * 10 + (unsigned)(*p - '0');
    }
    return value <= 84; // Verified 0 dB ceiling, also checked by audio.py.
}
#define SD_PREFIX "/storage/SD/"
// Accept the partition loop only when it belongs to the managed SD image.
// Ordinary loops include the verified applications disk and must stay private.
static bool public_sd_loop(dev_t dev) {
    if (major(dev)!=7 || access("/run/diamond-sd-ready",F_OK)) return false;
    char path[128], backing[PATH_MAX];
    snprintf(path,sizeof path,"/sys/dev/block/7:%u/loop/backing_file",minor(dev));
    FILE *file=fopen(path,"r");
    if (!file) return false;
    bool valid=fgets(backing,sizeof backing,file) &&
        !strcmp(backing,"/storage/.diamond-card/storage/share.img\n");
    fclose(file);
    struct stat image;
    return valid && !lstat("/storage/.diamond-card/storage/share.img",&image) &&
        S_ISREG(image.st_mode) && diamond_sd_device(image.st_dev);
}

static int bind_public_library(const char *inbox) {
    int root=open("/storage/SD",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (root<0) return 0;
    struct stat st;
    int result=0;
    if (!fstat(root,&st) && public_sd_loop(st.st_dev)) {
        if (books_app()) {
            diamond_bind_directory(root,"books",RUNTIME "/tmp/books-share",false,false);
        } else if (inbox) {
            const char *target = !strcmp(inbox,"windows") ? RUNTIME DIAMOND_WIN_PUBLIC : RUNTIME "/tmp/DIAMOND";
            if (new_directory(target,0755,0) && !(unified && errno==EEXIST)) result=-1;
            else result=diamond_bind_inbox(root,target,inbox,false);
        }
    }
    close(root);
    return result;
}

static int select_sd_media(const char *path) {
    char copy[PATH_MAX];
    if (strlen(path) >= sizeof copy || access("/run/diamond-sd-ready", F_OK)) return -1;
    strcpy(copy, path);
    int fd = open("/storage/SD", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return -1;
    // Pin each component without following card symlinks. The app receives
    // just the file descriptor's read-only bind, never the whole card.
    char *rest = copy, *part;
    while ((part = strsep(&rest, "/")) != NULL) {
        if (!*part || !strcmp(part, ".") || !strcmp(part, "..") ||
            !strcasecmp(part, ".diamond-android") || !strcasecmp(part, ".diamond-box86") ||
            !strcasecmp(part, ".diamond-windows") || !strcasecmp(part, ".diamond-contacts") ||
            !strncasecmp(part, ".diamond-extract-", sizeof(".diamond-extract-") - 1)) {
            close(fd); errno = EPERM; return -1;
        }
        int next = openat(fd, part, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK | (rest ? O_DIRECTORY : 0));
        close(fd);
        if (next < 0) return -1;
        fd = next;
        if (!rest) {
            struct stat st;
            if (strlen(part) > NAME_MAX || fstat(fd, &st) || !S_ISREG(st.st_mode) ||
                (!diamond_sd_device(st.st_dev) && !public_sd_loop(st.st_dev))) {
                close(fd); errno = EINVAL; return -1;
            }
            strcpy(selected_name, part);
            selected_fd = fd;
            return 0;
        }
    }
    close(fd); errno = EINVAL; return -1;
}
static int select_file(const char *path, bool executable) {
    if (!executable && !strncmp(path, SD_PREFIX, sizeof(SD_PREFIX)-1))
        return select_sd_media(path + sizeof(SD_PREFIX)-1);
    char media_root[PATH_MAX];
    if (strncmp(path, "/storage/Device/", 16) || !realpath("/storage/Device", media_root) ||
        !realpath(path, selected)) return -1;
    size_t root_length = strlen(media_root);
    if (strncmp(selected, media_root, root_length) || selected[root_length] != '/') { errno = EPERM; return -1; }
    selected_fd = open(selected, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    struct stat st;
    if (selected_fd < 0 || fstat(selected_fd, &st) || !S_ISREG(st.st_mode)) { errno = EINVAL; return -1; }
    const char *base = strrchr(selected, '/');
    if (!base || strlen(base + 1) > NAME_MAX || !base[1]) { errno = EINVAL; return -1; }
    strcpy(selected_name, base + 1);
    if (executable) {
        if (!(st.st_mode & 0111)) { errno = EACCES; return -1; }
        unsigned char header[52];
        if (pread(selected_fd, header, sizeof header, 0) != sizeof header ||
            memcmp(header, "\177ELF", 4) || header[4] != 1 || header[5] != 1 ||
            header[18] != 40 || header[19] != 0) { errno = ENOEXEC; return -1; }
    }
    return 0;
}
static bool guest_storage_failed;
// Only the active Power Engine session is visible inside the launch chroot.
// Bind the directory so atomic replacement of commands remains observable.
static int debug_mount_session(const char *id) {
    if (!id || strlen(id)!=36 || strspn(id,"0123456789abcdef-")!=36) {errno=EINVAL;return -1;}
    const char *parts[]={debug_id,"PowerBridgeDebug",id};
    char target[PATH_MAX]=RUNTIME DEBUG_EXCHANGE;
    if (new_directory(target,0755,0)) return -1;
    int fd=open(DEBUG_FILES,O_DIRECTORY|O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    if (fd<0) return -1;
    for (size_t i=0;i<sizeof parts/sizeof parts[0];i++) {
        int next=openat(fd,parts[i],O_DIRECTORY|O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
        close(fd);
        if (next<0) return -1;
        fd=next;
        size_t left=sizeof target-strlen(target);
        if (!root_entry(fd,true) || snprintf(target+strlen(target),left,"/%s",parts[i])>=(int)left ||
            new_directory(target,0755,0)) {close(fd);return -1;}
    }
    char source[64];
    snprintf(source,sizeof source,"/proc/self/fd/%d",fd);
    int result=mount(source,target,NULL,MS_BIND,NULL);
    close(fd);
    if (result || mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NOSUID|MS_NOEXEC|MS_NODEV,NULL)) return -1;
    debug_exchange=true;
    return 0;
}
static int debug_mount(void) {
    if (debug_kind==DEBUG_APP_LINUX) {
        for (char **arg=debug_args;*arg;arg++)
            if (!strcmp(*arg,"--power-bridge-debug") && debug_mount_session(arg[1])) return -1;
    }
    if (debug_kind==DEBUG_APP_APK) {
        if (diamond_bind_android_sd(RUNTIME "/tmp/diamond-android",RUNTIME "/tmp/diamond-sd-mount",APP_UID)) {
            guest_storage_failed=true;
            return -1;
        }
        return diamond_debug_apk_mount(debug_program,debug_source,RUNTIME);
    }
    if (debug_kind==DEBUG_APP_WINDOWS &&
        diamond_bind_sd_environment(RUNTIME DIAMOND_WIN_HOME,RUNTIME "/tmp/diamond-sd-mount",APP_UID,".diamond-windows")) {
        guest_storage_failed=true;
        return -1;
    }
    const char *target=RUNTIME DEBUG_TARGET;
    if (*debug_entry ? new_directory(target,0755,0) : regular(target,0755)) return -1;
    if (diamond_debug_guest_bind(debug_package,debug_source,target,false)) return -1;
    if (debug_kind==DEBUG_APP_WINDOWS)
        return mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|MS_NOSUID|MS_NODEV,NULL);
    return 0;
}
static int shared_runtime(bool service) {
    struct stat st;
    if (lstat(RUNTIME, &st) || !S_ISDIR(st.st_mode)) return -1;
    bool j13 = !access("/etc/j13-version", F_OK);
    bool android = !service && !strcmp(app_id,"android");
    bool windows = !service && !strcmp(app_id,"box86");
    bool virtua = !service && !strcmp(app_id,"virtua");
    bool launcher = android || windows || virtua;
    unified=virtua && catalog_only() && !access(RUNTIME DIAMOND_COLLECTION_MODULE,R_OK);
    if (windows && access(RUNTIME "/usr/bin/diamond-windows",X_OK)) return -1;
    bool j13_profiles = j13 && launcher;
    if (unshare(CLONE_NEWNS | CLONE_NEWIPC) || mount(NULL, "/", NULL, MS_REC | MS_PRIVATE, NULL)) return -1;
    if (bind_mount(RUNTIME, RUNTIME, true)) return -1;
    const struct diamond_sd_profile inbox = {
        windows ? RUNTIME DIAMOND_WIN_SD : RUNTIME "/tmp/SD",
        android ? "android" : windows ? "windows" : "virtua"
    };
    if (!service) {
        if (bind_mount(SESSION "/tmp", RUNTIME "/tmp", false)) return -1;
        if ((android || unified || (debug_id && debug_kind==DEBUG_APP_APK)) &&
            !access("/run/diamond-alerts/android",F_OK) &&
            (new_directory(RUNTIME "/tmp/diamond-alerts",0755,0) ||
             bind_mount("/run/diamond-alerts", RUNTIME "/tmp/diamond-alerts",true))) return -1;
        if ((windows || unified) && diamond_windows_volumes(RUNTIME DIAMOND_WIN_VOLUMES)) return -1;
        if (windows && *guest_entry) {
            if (bind_windows_entry(RUNTIME WINDOWS_MOUNT,guest_entry,&windows_lease)) return -1;
        } else if (windows || unified) bind_app_views(RUNTIME WINDOWS_MOUNT,unified ? RUNTIME VIRTUA_MOUNT : NULL);
        if (launcher && new_directory(inbox.target, 0755, 0)) return -1;
        if (unified && new_directory(RUNTIME DIAMOND_WIN_SD,0755,0)) return -1;
        if (unified && card_access && !managed_profiles && !j13 &&
            (bind_public_library("android") || bind_public_library("windows"))) return -1;
        if (card_access && !managed_profiles && (launcher || books_app()) && bind_public_library(launcher ? inbox.name : NULL)) return -1;
    }
    // Do not pin an SD mount in a service or device-only app namespace.
    if ((service || !card_access || managed_profiles) && umount2("/storage/SD", MNT_DETACH) && errno!=EINVAL && errno!=ENOENT) return -1;
    if ((service || !card_access || (j13 && !j13_profiles)) && umount2("/storage/.diamond-card", MNT_DETACH) && errno!=EINVAL && errno!=ENOENT) return -1;
    if (((service || (!debug_id && !camera_app() && !neogeo_app() && !books_app())) && (bind_mount("/run",RUNTIME "/run",false) || bind_mount("/sys",RUNTIME "/sys",true))) ||
        mount("proc", RUNTIME "/proc", "proc", MS_NOSUID | MS_NODEV | MS_NOEXEC, NULL)) return -1;
    if (service) {
        if (bind_mount("/run/diamond-services/var", RUNTIME "/var", false) ||
            bind_mount("/dev", RUNTIME "/dev", false) ||
            mount("tmpfs", RUNTIME "/tmp", "tmpfs", MS_NOSUID | MS_NODEV, "mode=1777,size=32m")) return -1;
    } else {
        const char *home_source = native_app() ? "/run/diamond-data/native" : "/run/diamond-data/apps";
        const char *home_target = native_app() ? RUNTIME "/home/diamond" : RUNTIME "/home/diamond-app";
        if (!debug_id && !camera_app() && !neogeo_app() && !books_app() && !launcher && (bind_mount(home_source, home_target, false) ||
            bind_mount("/run/diamond-data/media", RUNTIME "/storage/Device", false))) return -1;
        if (bind_mount(SESSION "/scanout", RUNTIME "/tmp/scanout", false) ||
            bind_mount(SESSION "/x11", RUNTIME "/tmp/.X11-unix", false) ||
            bind_mount(SESSION "/bridge", RUNTIME "/tmp/bridge", false) ||
            mount("tmpfs", RUNTIME "/dev", "tmpfs", MS_NOSUID, "mode=0755,size=2m")) return -1;
#ifdef DIAMOND_BOX64
        if (((debug_id && debug_kind == DEBUG_APP_WINDOWS) || windows) &&
            wine32_prepare_runtime() < 0) {
            fprintf(stderr, "Failed to mount Wine WoW64: %s\n", strerror(errno));
            return -1;
        }
#endif
        if ((windows && *guest_entry) || (debug_id && debug_kind==DEBUG_APP_WINDOWS))
            diamond_prefetch_windows(RUNTIME);
        if (debug_id&&debug_mount()) return -1;
        if (books_app()) {
            if (card_access && !j13) books_card(RUNTIME "/tmp/books-sd", RUNTIME "/tmp/diamond-sd-mount");
            books_volume("/run/diamond-data/media", RUNTIME "/tmp/books-device", false, true);
            books_volume("/run/diamond-data/apps", RUNTIME "/tmp/books-state", true, true);
        }
        if (neogeo_app()) {
            neogeo_sd_ready = card_access && !j13 && !diamond_bind_sd_environment(RUNTIME "/tmp/diamond-neogeo",
                RUNTIME "/tmp/diamond-sd-mount", APP_UID, "NeoGeo");
            if (neogeo_game && !neogeo_sd_ready) { guest_storage_failed=true; return -1; }
        }
        if (camera_app()) {
            (void)diamond_camera_nodes(RUNTIME,APP_UID);
            camera_sd_ready=card_access && !j13 && diamond_camera_sd(RUNTIME,APP_UID);
        }
        if (unified) {
            const struct diamond_sd_profile profiles[]=DIAMOND_COLLECTION_PROFILES(RUNTIME);
            const struct diamond_sd_profile sd[]=DIAMOND_COLLECTION_INBOXES(RUNTIME,"SD");
            if ((j13_profiles || managed_profiles) ? managed_collection(managed_profiles) :
                    diamond_bind_sd_library(RUNTIME "/tmp/diamond-sd-mount",APP_UID,profiles,3,sd,3)) {
                guest_storage_failed=true;
                return -1;
            }
        } else if (launcher) {
            const struct diamond_sd_profile profile = android
                ? (struct diamond_sd_profile){RUNTIME "/tmp/diamond-android", ".diamond-android"}
                : windows ? (struct diamond_sd_profile){RUNTIME DIAMOND_WIN_HOME, ".diamond-windows"}
                          : (struct diamond_sd_profile){RUNTIME "/tmp/diamond-box86", ".diamond-box86"};
            // Only unmanaged cards need a private mount. A managed
            // profile must stay on the verified service mount.
            const char *scratch=windows ? RUNTIME DIAMOND_WIN_SCRATCH : RUNTIME "/tmp/diamond-sd-mount";
            if ((j13_profiles || managed_profiles) ? managed_profile(&profile,&inbox,managed_profiles) :
                diamond_bind_sd_profiles(scratch,APP_UID,&profile,1,&inbox)) {
                guest_storage_failed=true;
                fprintf(stderr,"Cannot open the %s SD profile: %s\n",inbox.name,strerror(errno));
                return -1;
            }
        }
        if ((j13_profiles || managed_profiles) && umount2(J13_CARD,MNT_DETACH)) return -1;
        if (!strcmp(app_id,"xbox")) {
            if (new_directory(RUNTIME "/tmp/xbox-credentials",0700,0)) return -1;
            if (storage_ready("/run/diamond-storage-kind",0)) {
                char kind[8]={0};
                int marker=open("/run/diamond-storage-kind",O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
                ssize_t count=marker<0?-1:read(marker,kind,sizeof kind-1);
                if(marker>=0)close(marker);
                if(count==5&&!memcmp(kind,"emmc\n",5))
                    xbox_credentials=diamond_bind_xbox_credentials("/run/diamond-data/system",RUNTIME "/tmp/xbox-credentials",APP_UID,true);
                else if(count==4&&!memcmp(kind,"ram\n",4))
                    xbox_credentials=diamond_bind_xbox_credentials("/run/diamond-data/system",RUNTIME "/tmp/xbox-credentials",APP_UID,false);
            }
            fprintf(stderr,"Xbox: %s\n",xbox_credentials?"private credential storage ready":"verified credential storage unavailable; temporary sign-in only");
        }
        if (private_basic_device("null", 1, 3) || private_basic_device("zero", 1, 5) ||
            private_basic_device("random", 1, 8) || private_basic_device("urandom", 1, 9)) return -1;
        if (!debug_id && !native_app() && !camera_app() && !neogeo_app() && !books_app() && !catalog_only())
            prepare_render_node(APP_UID);
        if (windows && !*render_node && !catalog_only()) prepare_windows_gles();
        if (new_directory(RUNTIME "/dev/shm", 01777, 0) ||
            mount("tmpfs", RUNTIME "/dev/shm", "tmpfs", MS_NOSUID | MS_NODEV, "mode=1777,size=64m") ||
            new_directory(RUNTIME "/dev/input", 0755, 0)) return -1;
        if (gamepad) {
            struct stat ui;
            if (lstat("/dev/uinput", &ui) || !S_ISCHR(ui.st_mode) ||
                regular(RUNTIME "/dev/uinput", 0600) || bind_mount("/dev/uinput", RUNTIME "/dev/uinput", false)) return -1;
        }
        DIR *sound = opendir("/dev/snd");
        if (sound) {
            if (new_directory(RUNTIME "/dev/snd", 0755, 0)) { closedir(sound); return -1; }
            struct dirent *entry;
            while ((entry = readdir(sound))) {
                char source[PATH_MAX], target[PATH_MAX]; struct stat node;
                snprintf(source, sizeof source, "/dev/snd/%s", entry->d_name);
                snprintf(target, sizeof target, RUNTIME "/dev/snd/%s", entry->d_name);
                if (!lstat(source, &node) && S_ISCHR(node.st_mode)) {
                    if (mknod(target, S_IFCHR | 0660, node.st_rdev) || chown(target, 0, APP_UID)) {
                        closedir(sound); return -1;
                    }
                }
            }
            closedir(sound);
        }
        if (selected_fd >= 0) {
            char source[64], target[PATH_MAX];
            snprintf(source, sizeof source, "/proc/self/fd/%d", selected_fd);
            snprintf(target, sizeof target, RUNTIME "/tmp/selected");
            if (regular(target, !strcmp(app_id, "games") ? 0755 : 0444) || bind_mount(source, target, true)) return -1;
            if (!strcmp(app_id, "games")) {
                char parent[PATH_MAX]; strcpy(parent, selected);
                *strrchr(parent, '/') = 0;
                if (new_directory(RUNTIME "/tmp/game", 0755, 0) || bind_mount(parent, RUNTIME "/tmp/game", true)) return -1;
            }
        }
    }
    if (access("/run/diamond-services/machine-id", R_OK) == 0 &&
        bind_mount("/run/diamond-services/machine-id", RUNTIME "/etc/machine-id", true)) return -1;
    if (bind_mount("/run/diamond-services/resolv.conf", RUNTIME "/etc/resolv.conf", true)) return -1;
    return 0;
}
static void environment(uid_t uid) {
    clearenv();
    setenv("PATH", "/usr/bin:/usr/sbin:/bin:/sbin", 1);
    const char *home = uid == NATIVE_UID ? "/home/diamond" : "/home/diamond-app";
    setenv("HOME", home, 1); setenv("TMPDIR", "/tmp", 1);
    setenv("LANG", "C.UTF-8", 1); setenv("LC_ALL", "C.UTF-8", 1);
    setenv("DISPLAY", display_name, 1);
    setenv("XDG_RUNTIME_DIR", "/tmp/user-runtime", 1);
    char path[80];
    snprintf(path, sizeof path, "%s/cache", home); setenv("XDG_CACHE_HOME", path, 1);
    snprintf(path, sizeof path, "%s/config", home); setenv("XDG_CONFIG_HOME", path, 1);
    snprintf(path, sizeof path, "%s/data", home); setenv("XDG_DATA_HOME", path, 1);
    char w[16], h[16]; snprintf(w, sizeof w, "%u", width); snprintf(h, sizeof h, "%u", height);
    setenv("DIAMOND_APP_WIDTH", w, 1); setenv("DIAMOND_APP_HEIGHT", h, 1);
    setenv("DBUS_SYSTEM_BUS_ADDRESS", "unix:path=/run/dbus/system_bus_socket", 1);
    setenv("DBUS_SESSION_BUS_ADDRESS", SESSION_BUS_ADDRESS, 1);
    setenv("FONTCONFIG_PATH", "/etc/fonts", 1);
    setenv("SDL_AUDIODRIVER", "alsa", 1);
    setenv("SDL_VIDEODRIVER", "x11", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    setenv("MOZ_ENABLE_WAYLAND", "0", 1);
    setenv("SSL_CERT_FILE", "/etc/ssl/certs/ca-certificates.crt", 1);
}
static int restrict_child(uid_t uid) {
    if (prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0) &&
        (errno!=EINVAL || !diamond_legacy_restrictions(true))) {
        errno=EPERM;
        return -1;
    }
    return setgroups(0,NULL) || setresgid(uid,uid,uid) || setresuid(uid,uid,uid) ? -1 : 0;
}

// Start only the trusted server at boot. The foreground launcher gets a
// separate mount namespace, X server and /tmp, but the same Wine socket
// directory and the same SD prefix inode. Never mount an unknown card here.
static int warm_runtime(bool managed, const struct stat *expected, pid_t parent) {
    if (unshare(CLONE_NEWNS | CLONE_NEWIPC) || mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL) ||
        bind_mount(RUNTIME,RUNTIME,true) ||
        mount("tmpfs",RUNTIME "/tmp","tmpfs",MS_NOSUID|MS_NODEV,"mode=1777,size=8m") ||
        mount("tmpfs",RUNTIME "/run","tmpfs",MS_NOSUID|MS_NODEV,"mode=0755,size=1m") ||
        mkdir(RUNTIME "/run/user",0755) || mkdir(RUNTIME "/run/user/65534",0700) ||
        bind_mount("/run/user/65534",RUNTIME "/run/user/65534",false) ||
        mount("proc",RUNTIME "/proc","proc",MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL) ||
        mount("tmpfs",RUNTIME "/dev","tmpfs",MS_NOSUID,"mode=0755,size=1m") ||
        private_basic_device("null",1,3) || private_basic_device("zero",1,5) ||
        private_basic_device("random",1,8) || private_basic_device("urandom",1,9)) return 1;
    // /proc/self/fd must refer to the cloned mount, not its parent namespace.
    int card=managed ? j13_card_root() : diamond_sd_mounted_root();
    struct stat current;
    if (card<0 || fstatat(card,".diamond-windows",&current,AT_SYMLINK_NOFOLLOW) ||
        current.st_dev!=expected->st_dev || current.st_ino!=expected->st_ino ||
        diamond_bind_sd_profile(card,RUNTIME DIAMOND_WIN_HOME,APP_UID,".diamond-windows")) return 1;
    close(card);
    if (umount2("/storage/SD",MNT_DETACH) && errno!=EINVAL && errno!=ENOENT) return 1;
    if (umount2("/storage/.diamond-card",MNT_DETACH) && errno!=EINVAL && errno!=ENOENT) return 1;
#ifdef DIAMOND_BOX64
    if (wine32_prepare_runtime()<0) return 1;
#endif
    if (chroot(RUNTIME) || chdir("/") || restrict_child(APP_UID)) return 1;
    // Changing credentials clears the parent-death signal.
    if (prctl(PR_SET_PDEATHSIG,SIGTERM) || getppid()!=parent) return 1;
    clearenv();
    setenv("LANG","C.UTF-8",1);
    execl("/usr/bin/diamond-windows","diamond-windows","--warm-server",(char *)NULL);
    return 1;
}

static int warm_windows(void) {
    if (geteuid()!=0 || access(RUNTIME "/usr/bin/diamond-windows",X_OK)) return 1;
    diamond_prefetch_display(RUNTIME,true,true);
    if (directory("/run/user",0755,0) ||
        (!mkdir("/run/user/65534",0700) && chown("/run/user/65534",APP_UID,APP_UID)) ||
        directory("/run/user/65534",0700,APP_UID)) return 1;
    bool managed = !access("/etc/j13-version",F_OK);
    if (managed && j13_request_profiles()<0) return 0;
    int card=managed ? j13_card_root() : diamond_sd_mounted_root();
    if (card<0) return 0;
    struct stat st;
    if (fstatat(card,".diamond-windows",&st,AT_SYMLINK_NOFOLLOW) || !S_ISDIR(st.st_mode)) {
        close(card);
        return 0;
    }
    close(card);
    struct sigaction action={.sa_handler=signal_stop};
    sigaction(SIGTERM,&action,NULL);
    sigaction(SIGINT,&action,NULL);
    pid_t parent=getpid(), server=fork();
    if (server==0) {
        signal(SIGTERM,SIG_DFL);
        _exit(warm_runtime(managed,&st,parent));
    }
    if (server<0) return 1;
    int status;
    while (!stop_requested && access("/run/diamond-shutdown",F_OK) &&
           access("/run/diamond-usb-shutdown",F_OK) &&
           (managed ? !access(J13_GRANT,F_OK) : access("/run/diamond-sd-export",F_OK))) {
        pid_t done=waitpid(server,&status,WNOHANG);
        if (done==server) return 0;
        if (done<0 && errno!=EINTR) return 1;
        usleep(500000);
    }
    // Keep the lease until Wine has flushed and exited.
    kill(server,SIGTERM);
    while (waitpid(server,&status,0)<0 && errno==EINTR) {}
    return 0;
}
static void child_error(const char *role, const char *operation) {
    fprintf(stderr, "diamond-app: %s %s failed: %s\n", role, operation, strerror(errno));
    _exit(126);
}
static int debug_exec(void) {
    if (debug_kind==DEBUG_APP_APK) return diamond_debug_apk_exec(debug_install_only,false);
    char path[PATH_MAX];
    if (snprintf(path,sizeof path,DEBUG_TARGET "%s%s",*debug_entry?"/":"",debug_entry)>=(int)sizeof path) {
        errno=ENAMETOOLONG; return -1;
    }
    if (setenv("HOME","/tmp/home",1)||setenv("XDG_CONFIG_HOME","/tmp/home/config",1)||
        setenv("XDG_DATA_HOME","/tmp/home/data",1)||setenv("XDG_CACHE_HOME","/tmp/home/cache",1)||
        setenv("DIAMOND_DEBUG_APP_ID",debug_id,1)) return -1;
    // Previously packaged LinuxArm PowerGame templates read the v1 names.
    if (debug_exchange && (setenv("DIAMOND_EXCHANGE",DEBUG_EXCHANGE,1) ||
        setenv("MIXOS_EXCHANGE",DEBUG_EXCHANGE,1) || setenv("MIXOS_DEBUG_APP_ID",debug_id,1))) return -1;
    // Reopen from the private mount (original userdata descriptor remains
    // on a noexec mount) and compare with the pinned package entry.
    int fd=open(path,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    struct stat pin,now;
    if (fd<0 || fstat(debug_program,&pin) || fstat(fd,&now)) return -1;
    if (pin.st_dev!=now.st_dev||pin.st_ino!=now.st_ino) {errno=ESTALE;return -1;}
    char *leaf=strrchr(path,'/');
    if (*debug_entry) {
        *leaf=0;
        int cwd=open(path,O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);
        if (cwd<0||fchdir(cwd)) return -1;
        close(cwd); *leaf='/';
    } else if (chdir("/tmp/home")) return -1;
    if (debug_kind==DEBUG_APP_WINDOWS) {
        if (diamond_debug_windows_preflight(fd)) return -1;
        return diamond_debug_windows_exec(fd,leaf+1,debug_args);
    }
    char *args[34]={(char*)debug_id};
    for (size_t i=0;i<32&&debug_args[i];++i) args[i+1]=debug_args[i];
    fexecve(fd,args,environ);
    return -1;
}
static pid_t child(char *const command[], uid_t uid, bool app, const char *role, const char *log_path, int inherited_fd) {
    pid_t pid = fork();
    if (pid != 0) return pid;
    if (log_path) {
        int log = open(log_path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, 0600);
        struct stat st;
        if (log < 0 || fstat(log, &st) || !S_ISREG(st.st_mode) || st.st_uid != 0 ||
            dup2(log, STDOUT_FILENO) < 0 || dup2(log, STDERR_FILENO) < 0) child_error(role, "log setup");
        close(log);
    }
    if (prctl(PR_SET_PDEATHSIG, SIGKILL)) child_error(role, "parent-death setup");
    if (getppid() != outer_pid) _exit(126);
    if (inherited_fd >= 0 && fcntl(inherited_fd, F_SETFD, 0) < 0) child_error(role, "readiness pipe setup");
    if (chroot(RUNTIME)) child_error(role, "chroot");
    if (chdir(app && !strcmp(app_id, "games") ? "/tmp/game" : "/tmp")) child_error(role, "working-directory setup");
    environment(uid);
    if (!app && uid == 0) {
        if (unified || !strcmp(app_id,"android") || (debug_id && debug_kind == DEBUG_APP_APK))
            setenv("DIAMOND_ANDROID_INPUT","1",1);
        if (!strcmp(app_id,"box86") || (debug_id && debug_kind == DEBUG_APP_WINDOWS))
            setenv("DIAMOND_WINDOWS_INPUT","1",1);
    }
    if (app && neogeo_app() && neogeo_sd_ready) setenv("DIAMOND_NEOGEO_SD","1",1);
    if (app && camera_app() && camera_sd_ready)
        (void)setenv("DIAMOND_CAMERA_OUTPUT","/tmp/diamond-camera",1);
    if (app && (unified || !strcmp(app_id,"android"))) setenv("DIAMOND_APK_ENVIRONMENT","1",1);
    if (app && unified) setenv("DIAMOND_UNIFIED_LAUNCHER","1",1);
    if (app && app_slot && catalog_app()) {
        if (!*guest_entry) {
            setenv("DIAMOND_TASKS","1",1);
            setenv("GSETTINGS_BACKEND","memory",1);
            setenv("GTK_A11Y","none",1);
        }
        else if (!strcmp(app_id,"android")) setenv("APK_STARTER_FROM_WINDOW","1",1);
        else setenv("DIAMOND_LAUNCH_ENTRY",guest_entry,1);
    }
    if (app && !strcmp(app_id, "xbox")) {
        setenv("GILRS_DISABLE_UDEV", "1", 1);
        setenv("OPENXCLOUD_DIAMOND_TOUCH_STATE", "1", 1);
        if (xbox_credentials) setenv("OPENXCLOUD_DIAMOND_CREDENTIALS", "/tmp/xbox-credentials", 1);
        else setenv("OPENXCLOUD_MEMORY_TOKENS", "1", 1);
    }
    if (restrict_child(uid)) child_error(role, "identity setup");
    // setresuid/setresgid clear the signal registered before chroot.
    if (prctl(PR_SET_PDEATHSIG,SIGKILL) || getppid()!=outer_pid) _exit(126);
    // A catalog only draws GTK tiles. Probe the 3D provider in each actual
    // guest, never serially on the path to showing the collection.
    if (app && catalog_only()) {
        setenv("GSK_RENDERER","cairo",1);
        setenv("GDK_DISABLE","vulkan,gl",1);
    } else if (app && !debug_id && !native_app() && !books_app() && !camera_app()) app_graphics();
    if (app&&debug_id) {
        debug_exec();
        child_error("USB Debug application","exec");
    }
    execv(command[0], command);
    perror(command[0]); _exit(127);
}
static bool child_running(pid_t pid, const char *role) {
    if (pid < 1) { fail_message("%s could not be started: %s", role, strerror(errno)); return false; }
    int status;
    pid_t result = waitpid(pid, &status, WNOHANG);
    if (result == 0 || (result < 0 && errno == EINTR)) return true;
    if (result == pid && WIFEXITED(status)) fail_message("%s exited with status %d before startup completed", role, WEXITSTATUS(status));
    else if (result == pid && WIFSIGNALED(status)) fail_message("%s stopped by signal %d during startup", role, WTERMSIG(status));
    else fail_message("%s startup wait failed: %s", role, strerror(errno));
    return false;
}

static bool display_reply(const char *bytes, size_t count, unsigned *number) {
    if (count < 2 || count > 6 || bytes[count - 1] != '\n') return false;
    unsigned value = 0;
    for (size_t i = 0; i + 1 < count; i++) {
        if (bytes[i] < '0' || bytes[i] > '9') return false;
        value = value * 10 + (unsigned)(bytes[i] - '0');
    }
    if (value > 65535) return false;
    *number = value; return true;
}
static bool ready_input(pid_t input) {
    FILE *f = fopen(SESSION "/bridge/input-ready", "r");
    if (!f) return false;
    long pid = 0; bool ready = fscanf(f, "%ld", &pid) == 1 && pid == input;
    fclose(f); return ready;
}
static bool ready_display(unsigned number) {
    struct stat socket, frame;
    char path[PATH_MAX]; snprintf(path, sizeof path, SESSION "/x11/X%u", number);
    if (lstat(path, &socket) || !S_ISSOCK(socket.st_mode) ||
        lstat(SESSION "/scanout/Xvfb_screen0", &frame) || !S_ISREG(frame.st_mode)) return false;
    uint64_t minimum = (uint64_t)width * height * 4;
    return frame.st_size >= (off_t)minimum && frame.st_size <= (off_t)(minimum + 1048576);
}
static bool wait_display(int fd, pid_t xvfb) {
    uint64_t deadline = now_ms() + 20000;
    char reply[8]; size_t used = 0;
    while (!stop_requested && now_ms() < deadline) {
        control_poll();
        if (!child_running(xvfb, "Xvfb")) return false;
        struct pollfd event = {.fd = fd, .events = POLLIN};
        int polled = poll(&event, 1, 20);
        if (polled < 0 && errno != EINTR) { fail_message("Xvfb readiness poll failed: %s", strerror(errno)); return false; }
        if (polled > 0 && (event.revents & (POLLIN | POLLHUP | POLLERR))) {
            ssize_t n = read(fd, reply + used, sizeof reply - used);
            if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue;
            if (n <= 0) { fail_message("Xvfb closed its readiness pipe before initializing; see xvfb.log"); return false; }
            used += (size_t)n;
            if (memchr(reply, '\n', used)) {
                unsigned number;
                if (!display_reply(reply, used, &number) || !ready_display(number)) {
                    fail_message("Xvfb returned an invalid or incomplete private display"); return false;
                }
                snprintf(display_name, sizeof display_name, ":%u", number);
                return true;
            }
            if (used == sizeof reply) { fail_message("Xvfb returned an oversized readiness reply"); return false; }
        }
    }
    if (!stop_requested) fail_message("Xvfb did not initialize within 20 seconds; see xvfb.log");
    return false;
}
static bool bus_reply(const char *bytes, size_t count) {
    const char prefix[] = SESSION_BUS_ADDRESS ",guid=";
    const size_t prefix_length = sizeof prefix - 1;
    if (count != prefix_length + 32 + 1 || memcmp(bytes, prefix, prefix_length) ||
        bytes[count - 1] != '\n') return false;
    for (size_t i = prefix_length; i < count - 1; i++) {
        char value = bytes[i];
        if (!((value >= '0' && value <= '9') || (value >= 'a' && value <= 'f') ||
              (value >= 'A' && value <= 'F'))) return false;
    }
    return true;
}
static bool wait_session_bus(int fd, pid_t session_bus, pid_t xvfb, pid_t input) {
    uint64_t deadline = now_ms() + 8000;
    char reply[128]; size_t used = 0;
    while (!stop_requested && now_ms() < deadline) {
        control_poll();
        if (!child_running(session_bus, "session bus") || !child_running(xvfb, "Xvfb") ||
            !child_running(input, "input bridge")) return false;
        struct pollfd event = {.fd = fd, .events = POLLIN};
        int polled = poll(&event, 1, 20);
        if (polled < 0 && errno != EINTR) {
            fail_message("Session bus readiness poll failed: %s", strerror(errno)); return false;
        }
        if (polled > 0 && (event.revents & (POLLIN | POLLHUP | POLLERR))) {
            ssize_t count = read(fd, reply + used, sizeof reply - used);
            if (count < 0 && (errno == EINTR || errno == EAGAIN)) continue;
            if (count <= 0) {
                fail_message("Session bus closed its readiness pipe before initializing; see app-session-bus.log"); return false;
            }
            used += (size_t)count;
            if (memchr(reply, '\n', used)) {
                struct stat bus;
                uid_t owner = native_app() ? NATIVE_UID : APP_UID;
                if (!bus_reply(reply, used) || lstat(SESSION "/tmp/session-bus", &bus) ||
                    !S_ISSOCK(bus.st_mode) || bus.st_uid != owner) {
                    fail_message("Session bus returned an invalid private address or socket"); return false;
                }
                return true;
            }
            if (used == sizeof reply) {
                fail_message("Session bus returned an oversized readiness reply"); return false;
            }
        }
    }
    if (!stop_requested) fail_message("Session bus did not initialize within 8 seconds; see app-session-bus.log");
    return false;
}
static int prepare_session(void) {
    if (directory("/run/diamond-app", 0700, 0)) return -1;
    // Preserve the original protocol and absolute paths in each namespace.
    // The dashboard opens the corresponding slot from the outer namespace.
    if (app_slot) {
        char slot[64];
        snprintf(slot,sizeof slot,"/run/diamond-app-%u",app_slot);
        if (directory(slot,0700,0) || unshare(CLONE_NEWNS) ||
            mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL) ||
            mount(slot,"/run/diamond-app",NULL,MS_BIND,NULL)) return -1;
    }
    int lock = open("/run/diamond-app/lock", O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB)) return -1;
    // Retain the lock in this supervisor, but never in its exec'd children.
    struct stat st;
    if (!lstat(SESSION, &st)) {
        if (!S_ISDIR(st.st_mode) || st.st_uid != 0 || nftw(SESSION, remove_entry, 32, FTW_DEPTH | FTW_PHYS)) return -1;
    } else if (errno != ENOENT) return -1;
    if (new_directory(SESSION, 0700, 0) || new_directory(SESSION "/tmp", 01777, 0) ||
        new_directory(SESSION "/scanout", 0700, APP_UID) || new_directory(SESSION "/x11", 01777, 0) ||
        new_directory(SESSION "/bridge", 0700, 0) ||
        new_directory(SESSION "/tmp/scanout", 0700, APP_UID) ||
        new_directory(SESSION "/tmp/.X11-unix", 01777, 0) ||
        new_directory(SESSION "/tmp/bridge", 0700, 0) ||
        new_directory(SESSION "/tmp/home", 0700, native_app() ? NATIVE_UID : APP_UID) ||
        new_directory(SESSION "/tmp/user-runtime", 0700, native_app() ? NATIVE_UID : APP_UID)) return -1;
    return lock;
}

static int control_open(void) {
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    strcpy(address.sun_path, "/run/diamond-app/control.sock");
    unlink(address.sun_path);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0) return -1;
    if (bind(fd, (struct sockaddr *)&address, sizeof address) || chmod(address.sun_path, 0600) || listen(fd, 4)) {
        close(fd); return -1;
    }
    return fd;
}
static void control_poll(void) {
    int client = accept4(control_fd, NULL, NULL, SOCK_NONBLOCK | SOCK_CLOEXEC);
    if (client < 0) return;
    struct ucred peer; socklen_t length = sizeof peer;
    char command[8];
    if (!getsockopt(client, SOL_SOCKET, SO_PEERCRED, &peer, &length) && peer.uid == 0) {
        struct pollfd event = {.fd = client, .events = POLLIN};
        ssize_t n = poll(&event, 1, 500) == 1 ? recv(client, command, sizeof command, MSG_DONTWAIT) : -1;
        if (n == 5 && !memcmp(command, "STOP\n", 5)) {
            stop_requested = 1;
            (void)send(client, "OK\n", 3, MSG_NOSIGNAL);
        }
    }
    close(client);
}
static int wait_session_stopped(void) {
    int fd = open("/run/diamond-app/lock", O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return errno == ENOENT ? 0 : 1;
    struct stat st;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != 0) { close(fd); return 1; }
    uint64_t deadline = now_ms() + 3500;
    do {
        if (flock(fd, LOCK_EX | LOCK_NB) == 0) { close(fd); return 0; }
        if (errno != EWOULDBLOCK && errno != EAGAIN && errno != EINTR) { close(fd); return 1; }
        usleep(20000);
    } while (now_ms() < deadline);
    close(fd);
    fprintf(stderr, "diamond-app: application shutdown did not finish before its deadline\n");
    return 1;
}
static int stop_session(void) {
    if (geteuid() != 0) return 1;
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    strcpy(address.sun_path, "/run/diamond-app/control.sock");
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return 1;
    if (connect(fd, (struct sockaddr *)&address, sizeof address)) {
        int error = errno; close(fd);
        return error == ENOENT || error == ECONNREFUSED ? wait_session_stopped() : 1;
    }
    struct ucred peer; socklen_t length = sizeof peer;
    if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &length) || peer.uid != 0) { close(fd); return 1; }
    struct timeval timeout = {.tv_sec = 3};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
    char reply[4] = {0};
    int ok = send(fd, "STOP\n", 5, MSG_NOSIGNAL) == 5 && recv(fd, reply, 3, 0) == 3 && !memcmp(reply, "OK\n", 3);
    close(fd); return ok ? wait_session_stopped() : 1;
}

static int launch(void) {
    cpu_set_t allowed;
    int available=sched_getaffinity(0,sizeof allowed,&allowed) ? -1 : CPU_COUNT(&allowed);
    fprintf(stderr,"diamond-app: %s CPUs online=%ld allowed=%d\n",app_id,sysconf(_SC_NPROCESSORS_ONLN),available);
    uint64_t started=now_ms();
    bool catalog=catalog_app();
    // Acquire the profile lease before prepare_session snapshots the mount
    // namespace. Otherwise a first launch cannot see the newly mounted SD.
    if (catalog && !access("/etc/j13-version",F_OK) && j13_request_profiles()<0) {
        fail_message("The SD card is unavailable for applications.");
        save_failure(false,false);
        return 1;
    }
    if (!debug_install_only) diamond_prefetch_display(RUNTIME, catalog || native_app() || camera_app() || books_app(), catalog && !*guest_entry);
    if (!debug_install_only && ((!strcmp(app_id, "android") && *guest_entry) || (debug_id && debug_kind == DEBUG_APP_APK)))
        diamond_prefetch_android(RUNTIME);
    int lock = prepare_session();
    if (lock < 0) { fail_message("Prepare application session failed: %s", strerror(errno)); save_failure(false, false); return 1; }
    session_owned = true;
    if ((control_fd = control_open()) < 0 || shared_runtime(false)) {
        if (guest_storage_failed)
            fail_message("A writable ext4 SD card is required. Check the card and try again.");
        else
            fail_message("Prepare application runtime failed: %s", strerror(errno));
        save_failure(false, false);
        unlink("/run/diamond-app/control.sock");
        if (control_fd >= 0) close(control_fd);
        close(lock); return 1;
    }
    if (debug_install_only) {
        // Install-only is a real APK Starter task, with no window/app launch.
        pid_t app=child(NULL,APP_UID,true,"APK installation",NULL,-1);
        int status=1, done_status;
        uint64_t deadline=now_ms()+10*60*1000;
        while (app>0 && !stop_requested && now_ms()<deadline) {
            control_poll();
            pid_t done=waitpid(app,&done_status,WNOHANG);
            if (done==app) {
                status=WIFEXITED(done_status)?WEXITSTATUS(done_status):128+WTERMSIG(done_status);
                app=-1;break;
            }
            if (done<0&&errno!=EINTR) break;
            usleep(20000);
        }
        if (app>0) {
            kill(app,SIGTERM);
            deadline=now_ms()+2000;
            while (now_ms()<deadline && waitpid(app,&done_status,WNOHANG)==0) usleep(20000);
        }
        // Stop adopted descendants as well, retaining the installer's exact
        // observed status whenever it completed.
        stop_children();
        unlink("/run/diamond-app/control.sock"); close(control_fd); close(lock); return status;
    }
    char geometry[40], w[16], h[16];
    snprintf(geometry, sizeof geometry, "%ux%ux24", width, height);
    snprintf(w, sizeof w, "%u", width); snprintf(h, sizeof h, "%u", height);
    int notify[2];
    if (pipe2(notify, O_CLOEXEC | O_NONBLOCK)) {
        fail_message("Xvfb readiness pipe failed: %s", strerror(errno)); save_failure(false, false);
        unlink("/run/diamond-app/control.sock"); close(control_fd); close(lock); return 1;
    }
    char notify_number[16]; snprintf(notify_number, sizeof notify_number, "%d", notify[1]);
    // A headless X server otherwise loads Mesa's rasterizer at startup.
    // The GLES bridge supplies GLX directly. Retain the server extension
    // for render-node probes and programs that need it.
    bool glx=debug_id || *render_node || !(catalog_only() || native_app() || books_app() || camera_app() ||
              !strcmp(app_id,"virtua") || !strcmp(app_id,"box86"));
    char *xargv[] = {"/usr/bin/Xvfb", "-displayfd", notify_number, "-screen", "0", geometry, "-fbdir", "/tmp/scanout",
                     "-ac", "-nolisten", "tcp", "-noreset", "+extension", "XTEST", glx ? "+extension" : "-extension", "GLX", NULL};
    pid_t xvfb = child(xargv, APP_UID, false, "Xvfb", XVFB_LOG, notify[1]), input = -1, application = -1, session_bus = -1;
    close(notify[1]);
    int status = 1;
    bool display_ready = wait_display(notify[0], xvfb);
    close(notify[0]);
    uint64_t deadline;
    if (!display_ready) goto cleanup;
    fprintf(stderr, "diamond-app: Xvfb initialized display %s (%ux%u)\n", display_name, width, height);
    char *iargv[] = {"/usr/bin/diamond-app-input", "--socket", "/tmp/bridge/input.sock",
                     "--ready", "/tmp/bridge/input-ready", "--width", w, "--height", h,
                     (native_app() || camera_app() || books_app() || (neogeo_app() && !neogeo_game) || debug_id || !strcmp(app_id,"android") || !strcmp(app_id,"box86") || !strcmp(app_id,"virtua")) ? "--native-window" : gamepad ? "--gamepad" : NULL, NULL};
    input = child(iargv, 0, false, "input bridge", INPUT_LOG, -1);
    // X input and D-Bus are independent. Start both before waiting on
    // either readiness signal, and require both before launching the app.
    if (pipe2(notify, O_CLOEXEC | O_NONBLOCK)) {
        fail_message("Session bus readiness pipe failed: %s", strerror(errno)); goto cleanup;
    }
    char print_address[40]; snprintf(print_address, sizeof print_address, "--print-address=%d", notify[1]);
    char *bus_argv[] = {"/usr/bin/dbus-daemon", "--session", "--nofork", "--nopidfile",
                        "--address=" SESSION_BUS_ADDRESS, print_address, NULL};
    session_bus = child(bus_argv, native_app() ? NATIVE_UID : APP_UID, false, "session bus", BUS_LOG, notify[1]);
    bus_started = session_bus > 0;
    close(notify[1]);
    bool bus_ready = wait_session_bus(notify[0], session_bus, xvfb, input);
    close(notify[0]);
    if (!bus_ready) goto cleanup;
    deadline = now_ms() + 10000;
    while (!stop_requested && now_ms() < deadline && !ready_input(input)) {
        control_poll();
        if (!child_running(input, "input bridge") || !child_running(xvfb, "Xvfb") ||
            !child_running(session_bus, "session bus")) goto cleanup;
        usleep(20000);
    }
    if (stop_requested || !ready_input(input)) {
        if (!stop_requested) fail_message("Input bridge did not initialize within 10 seconds; see app-input.log");
        goto cleanup;
    }
    char *xbox[] = {"/usr/bin/openxcloud", NULL};
    const char *media_ext = strrchr(selected_name, '.');
    bool music_media = media_ext && !strcasecmp(media_ext, ".mp3");
    bool visual_media = media_ext && (!strcasecmp(media_ext, ".mp4") || !strcasecmp(media_ext, ".mkv") ||
                           !strcasecmp(media_ext, ".avi") || !strcasecmp(media_ext, ".mov") ||
                           !strcasecmp(media_ext, ".webm") || !strcasecmp(media_ext, ".m4v") ||
                           !strcasecmp(media_ext, ".mpeg") || !strcasecmp(media_ext, ".mpg"));
    char *media_music[] = {"/usr/bin/diamond-music", "/tmp/selected", w, h, selected_name, NULL};
    char *media_video[] = {"/usr/bin/diamond-video", "/tmp/selected", w, h, selected_name, NULL};
    char *media_fallback[] = {"/usr/bin/ffplay", "-noborder", "-autoexit", "-x", w, "-y", h, "/tmp/selected", NULL};
    char **media = music_media ? media_music : visual_media ? media_video : media_fallback;
    char *games[] = {"/tmp/selected", NULL};
    char script[128]; snprintf(script, sizeof script, "/opt/diamond/libexec/%s.py", app_id);
    char *native[] = {"/usr/bin/python3", script, NULL};
    char *camera[] = {"/usr/bin/python3", "/opt/diamond/bin/diamond-camera.py", NULL};
    char *android[] = {"/opt/diamond-apk/bin/apk-starter", *guest_entry ? guest_entry : NULL, NULL};
    char *virtua[] = {"/opt/diamond-apk/bin/diamond-virtua", NULL};
    char *box86[] = {"/opt/diamond-apk/bin/diamond-box86", NULL};
    char *neogeo[] = {"/usr/bin/neogeo", neogeo_game ? "--play" : NULL, (char *)neogeo_game, NULL};
    char *books[] = {"/usr/bin/python3", "-B", "/opt/diamond/books/reader.py", NULL};
    char **command = books_app() ? books : neogeo_app() ? neogeo : camera_app() ? camera : unified ? android : !strcmp(app_id,"virtua") ? virtua : !strcmp(app_id,"box86") ? box86 : !strcmp(app_id,"android") ? android : native_app() ? native :
                     !strcmp(app_id, "xbox") ? xbox : !strcmp(app_id, "media") ? media : games;
    uint64_t launching=now_ms();
    application = child(command, native_app() ? NATIVE_UID : APP_UID, true, app_id, NULL, -1);
    if (application < 0) { fail_message("Application process could not start: %s", strerror(errno)); goto cleanup; }
    if (debug_id) {
        FILE *pid=fopen(SESSION "/debug-pid","wx");
        if (pid) {fprintf(pid,"%ld %ld\n",(long)outer_pid,(long)application);fclose(pid);}
    }
    // An emulated Windows program can still be loading DLLs and probing
    // graphics after a minute. Keep processing stop requests and child exits.
    unsigned window_seconds=*guest_entry && !strcmp(app_id,"box86") ? 180 : 60;
    deadline=now_ms()+window_seconds*1000;
    while(!debug_id&&!stop_requested&&now_ms()<deadline){
        int fd=open(SESSION "/bridge/window-ready",O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
        bool matched=false;
        if(fd>=0){struct stat st;char actual[32]={0},expected[32];
            int n=snprintf(expected,sizeof expected,"%ld\n",(long)input);
            matched=!fstat(fd,&st)&&S_ISREG(st.st_mode)&&st.st_uid==0&&!(st.st_mode&022)&&
                st.st_size==n&&read(fd,actual,sizeof actual)==n&&!memcmp(actual,expected,(size_t)n);
            close(fd);}
        if(matched)break;
        control_poll();
        if(!child_running(application,app_id)||!child_running(input,"input bridge")||!child_running(xvfb,"Xvfb")||!child_running(session_bus,"session bus"))goto cleanup;
        usleep(20000);
    }
    if(stop_requested||now_ms()>=deadline){
        if(!stop_requested) {
            fprintf(stderr,"diamond-app: window-timeout %u\n",window_seconds);
            fail_message("Application window did not appear within %u seconds",window_seconds);
        }
        goto cleanup;
    }
    FILE *ready = fopen(SESSION "/ready", "wx");
    if (!ready) { fail_message("Application readiness marker failed: %s", strerror(errno)); goto cleanup; }
    fprintf(ready, "%ld\n", (long)outer_pid); fclose(ready);
    fprintf(stderr,"diamond-app: startup-ms %llu %llu\n",
            (unsigned long long)(launching-started),(unsigned long long)(now_ms()-launching));
    fprintf(stderr, "diamond-app: %s running on private %ux%u X11 display\n", app_id, width, height);
    for (;;) {
        control_poll();
        int child_status;
        pid_t done = waitpid(-1, &child_status, WNOHANG);
        if (done == application) {
            status = WIFEXITED(child_status) ? WEXITSTATUS(child_status) : 128 + WTERMSIG(child_status);
            if (status && !(status==42 && !strcmp(app_id,"virtua"))) fail_message("%s exited with status %d; see apps-runtime.log", app_id, status);
            break;
        }
        if (done == xvfb || done == input || done == session_bus) {
            const char *role = done == xvfb ? "Xvfb" : done == input ? "input bridge" : "session bus";
            int code = WIFEXITED(child_status) ? WEXITSTATUS(child_status) : 128 + WTERMSIG(child_status);
            fail_message("%s exited with status %d while the application was running", role, code); break;
        }
        if (stop_requested) { status = 0; break; }
        if (done < 0 && errno != EINTR) break;
        usleep(20000);
    }
cleanup:
    if (stop_requested && !failure[0]) status = 0;
    if (status && failure[0]) save_failure(xvfb > 0, input > 0);
    unlink(SESSION "/ready");
    unlink(SESSION "/debug-pid");
    unlink("/run/diamond-app/control.sock");
    if (control_fd >= 0) close(control_fd);
    if (diamond_inbox_worker>0 && waitpid(diamond_inbox_worker,NULL,WNOHANG)==0)
        kill(diamond_inbox_worker,SIGKILL);
    stop_children();
    close(lock); return status;
}
static int modem_udev_rules(void) {
    // Only the packaged modem classification rules run here. In
    // particular, global network-name/link rules must not rename wlan0.
    static const char *const rule_dirs[] = {
        RUNTIME "/usr/lib/udev/rules.d", RUNTIME "/etc/udev/rules.d",
        RUNTIME "/usr/local/lib/udev/rules.d", RUNTIME "/run/udev/rules.d"
    };
    for (unsigned i = 0; i < sizeof rule_dirs / sizeof rule_dirs[0]; i++) {
        if (access(rule_dirs[i], F_OK) == 0 && bind_mount("/run/diamond-services/udev-rules", rule_dirs[i], true)) {
            return -1;
        }
    }
    return 0;
}
static int service(int argc, char **argv) {
    const char *binary = service_binary(argv[0]);
    if (!binary) { fprintf(stderr, "diamond-app: unknown service\n"); return 2; }
    if (shared_runtime(true)) { perror("Prepare service runtime"); return 1; }
    if (!strcmp(argv[0], "systemd-udevd") && modem_udev_rules()) {
        perror("Prepare modem-only udev rules"); return 1;
    }
    if (chroot(RUNTIME) || chdir("/")) { perror("Enter service runtime"); return 1; }
    environment(0); unsetenv("DISPLAY"); unsetenv("DBUS_SESSION_BUS_ADDRESS");
    if (!strcmp(argv[0], "diamond-services")) {
        if (argc != 1) { fprintf(stderr, "diamond-app: diamond-services accepts no additional arguments\n"); return 2; }
        char *command[] = {"/usr/bin/python3", "/opt/diamond/libexec/services.py", "--daemon", NULL};
        execv(command[0], command);
    } else if (!strcmp(argv[0], "diamond-diagnostics")) {
        if (argc != 1) return 2;
        char *command[] = {"/usr/bin/python3", "/opt/diamond/libexec/modem_diagnostics.py", NULL};
        execv(command[0], command);
    } else if (!strcmp(argv[0], "diamond-sim-prepare")) {
        if (argc != 2 || (strcmp(argv[1], "prepare") && strcmp(argv[1], "status"))) return 2;
        char *command[] = {"/usr/bin/python3", "/opt/diamond/libexec/sim_prepare.py", argv[1], NULL};
        execv(command[0], command);
    } else if (!strcmp(argv[0], "diamond-audio")) {
        if (!audio_arguments(argc - 1, argv + 1)) return 2;
        char *command[] = {"/usr/bin/python3", "/opt/diamond/libexec/audio.py", argv[1], argc == 3 ? argv[2] : NULL, NULL};
        execv(command[0], command);
    } else if (!strcmp(argv[0], "systemd-udevd")) {
        if (argc != 1) return 2;
        setenv("SYSTEMD_LOG_TARGET", "console", 1);
        setenv("SYSTEMD_LOG_LEVEL", "notice", 1);
        char *command[] = {(char *)binary, "--resolve-names=never", "--children-max=4", NULL};
        execv(binary, command);
    } else if (!strcmp(argv[0], "polkitd")) {
        if (argc != 1) return 2;
        // Start the authority explicitly. D-Bus activation via its stripped
        // setuid helper cannot work in this image; authentication stays on.
        setenv("HOME", "/var/lib/polkit-1", 1);
        setenv("USER", "polkitd", 1); setenv("LOGNAME", "polkitd", 1);
        unsetenv("XDG_RUNTIME_DIR"); unsetenv("XDG_CACHE_HOME");
        unsetenv("XDG_CONFIG_HOME"); unsetenv("XDG_DATA_HOME");
        if (setgroups(0, NULL) || setresgid(POLKIT_UID, POLKIT_UID, POLKIT_UID) ||
            setresuid(POLKIT_UID, POLKIT_UID, POLKIT_UID) || prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)) {
            perror("polkitd identity"); return 1;
        }
        // --no-debug also discards fatal startup diagnostics in polkit126.
        // Keep stderr under the supervisor's existing bounded log instead.
        char *command[] = {(char *)binary, "--log-level=notice", NULL};
        execv(binary, command);
    } else {
        argv[0] = (char *)binary; execv(binary, argv);
    }
    perror(binary); return 127;
}
// Hold through namespace teardown. The SD owner takes this lock exclusively
// before handing a volume to configfs. A surviving LUN also blocks private
// automounts if the service manager exits while a host owns the card.
static int hold_card(void) {
    int fd=open("/run/diamond-sd.lock",O_RDWR|O_CLOEXEC|O_NOFOLLOW|O_CREAT,0600);
    if (fd<0) return -1;
    if (flock(fd,LOCK_SH|LOCK_NB)) { close(fd); return -1; }
    if (!access("/run/diamond-sd-export",F_OK) ||
        !access("/sys/kernel/config/usb_gadget/diamond-pc/functions/mass_storage.share/lun.0/file",F_OK)) {
        close(fd); errno=EBUSY; return -1;
    }
    return fd;
}
int main(int argc, char **argv) {
    bool plan = argc > 1 && !strcmp(argv[1], "--plan");
    if (plan) { argc--; argv++; }
    if (argc == 2 && !strcmp(argv[1],"warm-windows")) return plan ? 0 : warm_windows();
    if (argc == 2 && !strcmp(argv[1], "neogeo-library")) return plan ? 0 : hold_card()<0 ? 1 : neogeo_library(RUNTIME);
    if (argc == 2 && !strcmp(argv[1], "stop")) return plan ? 0 : stop_session();
    if (argc < 3) { fprintf(stderr, "Usage: diamond-app launch APP [FILE] --width W --height H | service NAME [ARGS] | debug-launch ID W H -- [ARGS]\n"); return 2; }
    if (!strcmp(argv[1], "service")) {
        if (!service_binary(argv[2]) || (!strcmp(argv[2], "diamond-services") && argc != 3) ||
            (!strcmp(argv[2], "polkitd") && argc != 3) ||
            (!strcmp(argv[2], "diamond-diagnostics") && argc != 3) ||
            (!strcmp(argv[2], "systemd-udevd") && argc != 3) ||
            (!strcmp(argv[2], "diamond-audio") && !audio_arguments(argc - 3, argv + 3)) ||
            (!strcmp(argv[2], "diamond-sim-prepare") && (argc != 4 || (strcmp(argv[3], "prepare") && strcmp(argv[3], "status"))))) return 2;
        if (plan) { printf("service=%s binary=%s uid=%u\n", argv[2], service_binary(argv[2]), !strcmp(argv[2], "polkitd") ? POLKIT_UID : 0); return 0; }
        if (geteuid() != 0) { fprintf(stderr, "diamond-app: service commands require root\n"); return 1; }
        return service(argc - 2, argv + 2);
    }
    const char *file = NULL;
    if (!strcmp(argv[1],"debug-launch")) {
        if (argc<6||argc>38||!app_name(argv[2])||!number(argv[3],&width)||!number(argv[4],&height)||
            strcmp(argv[5],"--")) return 2;
        debug_id=argv[2]; app_id="usb-debug"; debug_args=argv+6;
    } else {
        if (strcmp(argv[1], "launch") || !supported_app(argv[2])) return 2;
        if (!plan && (!strcmp(argv[2], "phone") || !strcmp(argv[2], "alice")) &&
            access("/run/diamond-modem-present", F_OK) != 0) {
            fprintf(stderr, "diamond-app: this application requires a cellular modem\n");
            return 2;
        }
        app_id=argv[2];
    }
    for (int i = 3; !debug_id && i < argc; i++) {
        if (!strcmp(argv[i], "--width") && i + 1 < argc && width == 0) { if (!number(argv[++i], &width)) return 2; }
        else if (!strcmp(argv[i], "--height") && i + 1 < argc && height == 0) { if (!number(argv[++i], &height)) return 2; }
        else if (neogeo_app() && !neogeo_game && !strcmp(argv[i], "--game") && i+1 < argc && neogeo_slug(argv[i+1]))
            neogeo_game = argv[++i];
        else if (argv[i][0] == '/' && file == NULL) file = argv[i];
        else return 2;
    }
    const char *slot=getenv("DIAMOND_APP_SLOT"), *entry=getenv("DIAMOND_LAUNCH_ENTRY");
    if (slot) {
        if (strlen(slot)!=1 || *slot<'1' || *slot>'6' || debug_id) return 2;
        app_slot=(unsigned)(*slot-'0');
    }
    if (entry) {
        if (!app_slot || !catalog_app() || !*entry || strlen(entry)>=sizeof guest_entry || strpbrk(entry,"\r\n")) return 2;
        if (!strcmp(app_id,"android")) {
            if (strlen(entry)>255 || !strchr(entry,'.') || strspn(entry,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._")!=strlen(entry)) return 2;
        } else if (*entry!='/' || strstr(entry,"/../")) return 2;
        strcpy(guest_entry,entry);
    }
    if (width < 320 || height < 200 || width > 1920 || height > 1200 || width < height) return 2;
    bool needs_file = !strcmp(app_id, "media") || !strcmp(app_id, "games");
    if (file && strncmp(file, "/storage/Device/", 16) &&
        (strcmp(app_id, "media") || strncmp(file, SD_PREFIX, sizeof(SD_PREFIX)-1))) return 2;
    if (needs_file != (file != NULL)) { fprintf(stderr, "diamond-app: media/games require one selected file\n"); return 2; }
    gamepad = neogeo_game || !strcmp(app_id, "xbox") || !strcmp(app_id, "games");
    if (plan&&debug_id) {
        printf("app=usb-debug id=%s width=%u height=%u uid=%u argv=%d\n",debug_id,width,height,APP_UID,argc-6);
        return 0;
    }
    if (plan) { printf("app=%s width=%u height=%u uid=%u gamepad=%u file=%s\n", app_id, width, height, native_app() ? NATIVE_UID : APP_UID, gamepad, file ? "selected" : "none"); return 0; }
    if (geteuid() != 0) { fprintf(stderr, "diamond-app: launch supervisor requires root\n"); return 1; }
    if (access("/run/diamond-shutdown", F_OK) == 0 || !storage_ready("/run/diamond-storage-kind", 0)) {
        fprintf(stderr, "diamond-app: application storage is not prepared or shutdown is in progress; inspect /run/diagnostics/storage.log\n");
        return 1;
    }
    if (!strcmp(app_id,"virtua") && !strncmp(guest_entry,VIRTUA_MOUNT "/",sizeof(VIRTUA_MOUNT))) {
        static char *no_args[]={NULL};
        debug_id=guest_entry+sizeof(VIRTUA_MOUNT);
        if (!app_name(debug_id)) return 2;
        debug_args=no_args;
        app_id="usb-debug";
        gamepad=true;
    }
    if (debug_id && debug_prepare()) {perror("Open installed USB Debug application");return 1;}
    if (debug_id && app_slot && debug_kind!=DEBUG_APP_LINUX) return 1;
    // Only private SD profiles and selected SD files require a local mount.
    // Books, Camera and the game menu can run with just device storage.
    bool needs_card = neogeo_game || !strcmp(app_id,"android") || !strcmp(app_id,"box86") || !strcmp(app_id,"virtua") ||
        (file && !strncmp(file, SD_PREFIX, sizeof(SD_PREFIX)-1)) ||
        (debug_id && (debug_kind==DEBUG_APP_APK || debug_kind==DEBUG_APP_WINDOWS));
    if (!debug_id && (!strcmp(app_id,"android") || !strcmp(app_id,"box86") || !strcmp(app_id,"virtua"))) {
        int card=native_profile_card();
        if (card>=0) { managed_profiles=true; close(card); }
    }
    if (needs_card || books_app() || camera_app() || neogeo_app())
        card_access = managed_profiles || hold_card() >= 0;
    if (needs_card && !card_access) {
        fprintf(stderr,"diamond-app: eject DIAMOND before opening files or profiles on the SD card.\n");
        return 1;
    }
    if (file && select_file(file, !strcmp(app_id, "games"))) { perror("Open selected application file"); return 1; }
    outer_pid = getpid();
    if (setpgid(0, 0) && getpgrp() != outer_pid) { perror("Own application group"); return 1; }
    if (prctl(PR_SET_CHILD_SUBREAPER, 1)) return 1;
    struct sigaction action = {.sa_handler = signal_stop}; sigemptyset(&action.sa_mask);
    sigaction(SIGTERM, &action, NULL); sigaction(SIGINT, &action, NULL); sigaction(SIGHUP, &action, NULL);
    signal(SIGPIPE, SIG_IGN);
    return launch();
}
