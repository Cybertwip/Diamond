// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <X11/Xlib.h>
#include <X11/Xatom.h>
#include <X11/Xutil.h>
#include <X11/XWDFile.h>
#include <arpa/inet.h>
#include <sys/mman.h>
#include <X11/keysym.h>
#include <X11/extensions/XTest.h>
#include <X11/extensions/Xdamage.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <poll.h>
#include <time.h>
#include <sched.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/inotify.h>
#include <sys/file.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <unistd.h>

#include "debug-app.h"
#include "debug-windows-view.h"
#include "app-gamepads.h"
#include "app-resolver.h"
#include "app-input-proxy.h"
#include "notification-overlay.h"
#include "video-scanout.h"
#include "../../common/xbox-credentials.h"
#include "../../common/neogeo.h"
#include "../../common/books.h"
#include "../../common/x11-window.h"
#include "../../common/app-keyboard.h"
static struct diamond_ime ime;
#include "../../common/camera-device.h"
#include "../../common/debug-apk.h"
#include "../../common/debug-windows.h"
#include "../../common/app-startup.h"
#define ROOT "/usb/system/apps"
#include "wine32-runtime.h"
static volatile sig_atomic_t resumed;
static int volume_level = -1;
static uint64_t volume_until;
static int keyboard_fd = -1;
static int notification_fd=-1, host_devices=-1, virtual_devices=-1;
static struct notification_header notification_frame;
static char *notification_pixels;
static bool notification_captured;
static bool notification_changed;
static bool notification_ack_pending;
#include "media-controls.h"
static int media_focus=PLAY_PAUSE;
static bool books, unified;
static int windows_lease = -1; /* Held until this supervisor exits. */
static bool dashboard_controls;
static bool music_controls, media_paused;
static uint64_t controls_until;
static bool keyboard_open;
static bool keyboard_pending;
static char *keyboard_pixels;
static Window browser_window, browser_focus;
static const char browser_dir[] = "/opt/firefox";
static char render_node[64];
static bool xbox_credentials;
static unsigned keyboard_top, browser_width, browser_height;

static bool read_exact_at(int fd, void *data, size_t size, off_t offset)
{
    char *bytes = data;
    while (size) {
        ssize_t n = pread(fd, bytes, size, offset);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        bytes += n;
        size -= (size_t)n;
        offset += n;
    }
    return true;
}

static bool update_notification(unsigned sequence)
{
    if(notification_fd<0||flock(notification_fd,LOCK_SH|LOCK_NB)<0)return false;
    struct notification_header header;
    struct stat info;
    bool valid=fstat(notification_fd,&info)==0&&info.st_size>=0&&
        (uint64_t)info.st_size<=sizeof header+NOTIFICATION_MAX_BYTES&&
        read_exact_at(notification_fd,&header,sizeof header,0)&&header.sequence==sequence&&
        notification_valid(&header,browser_width,browser_height,(size_t)info.st_size);
    char *next=NULL;
    if(valid&&header.bytes){next=malloc(header.bytes);valid=next&&read_exact_at(notification_fd,next,header.bytes,sizeof header);}
    (void)flock(notification_fd,LOCK_UN);
    if(!valid){free(next);return false;}
    free(notification_pixels);notification_pixels=next;notification_frame=header;
    notification_changed=true;return true;
}
static bool draw_notification(XImage *image)
{
    if(!notification_pixels)return true;
    return image->bits_per_pixel==32 &&
        notification_copy(image->data,(size_t)image->bytes_per_line*image->height,
            image->bytes_per_line,image->width,image->height,&notification_frame,notification_pixels,notification_frame.bytes);
}

/* The restart timer depends on this receipt. Loading the card into RAM
 * does not imply the user has seen it, especially during app startup. */
static void acknowledge_notification(void)
{
    if(!notification_ack_pending)return;
    char line[16];
    int len=snprintf(line,sizeof line,"A%08x\n",notification_frame.sequence);
    if(send(STDIN_FILENO,line,(size_t)len,MSG_NOSIGNAL)==len)
        notification_ack_pending=false;
}

static void update_keyboard(Display *display)
{
    if (!keyboard_pending || keyboard_fd < 0) return;
    if (flock(keyboard_fd, LOCK_SH | LOCK_NB) < 0) return;
    unsigned top;
    char *next=NULL;
    if (read_exact_at(keyboard_fd,&top,sizeof top,0) && top>=64 && top<browser_height) {
        size_t size=(size_t)(browser_height-top)*browser_width*4;
        next=malloc(size);
        if (next && !read_exact_at(keyboard_fd,next,size,4)) { free(next); next=NULL; }
    }
    flock(keyboard_fd,LOCK_UN);
    if (!next) return;
    if ((!keyboard_open || top!=keyboard_top) && browser_window)
        XMoveResizeWindow(display,browser_window,0,0,browser_width,top);
    free(keyboard_pixels);
    keyboard_pixels=next;
    keyboard_top=top;
    keyboard_open=true;
    keyboard_pending=false;
}
static void draw_keyboard(XImage *image)
{
    if (!keyboard_open || (unsigned)image->width!=browser_width || (unsigned)image->height!=browser_height) return;
    size_t row=(size_t)browser_width*4;
    if ((size_t)image->bytes_per_line==row) {
        memcpy(image->data+keyboard_top*row,keyboard_pixels,(browser_height-keyboard_top)*row);
    } else for (unsigned y=keyboard_top;y<browser_height;++y)
        memcpy(image->data+(size_t)y*image->bytes_per_line,keyboard_pixels+(y-keyboard_top)*row,row);
}

static uint64_t monotonic_ms(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000 + (uint64_t)now.tv_nsec / 1000000;
}

static void heartbeat(uint64_t *last)
{
    uint64_t now = monotonic_ms();
    if (!*last || now - *last >= 1000) {
        if (send(STDIN_FILENO, "H\n", 2, MSG_NOSIGNAL | MSG_DONTWAIT) == 2)
            *last = now;
    }
}

static void draw_volume(XImage *image)
{
    if (volume_level < 0 || monotonic_ms() >= volume_until ||
        image->width < 224 || image->height < 72)
        return;
    int left = image->width - 212;
    for (int y = 12; y < 72; ++y) {
        for (int x = 0; x < 200; ++x) {
            unsigned long color = 0x111e34;
            if (y >= 48 && y < 60 && x >= 12 && x < 188)
                color = x < 12 + 176 * volume_level / 6 ? 0x8d79ff : 0x39334e;
            else if (y >= 22 && y < 39 && x >= 16 && x < 30)
                color = 0xf6f5ff;
            else if (y >= 20 && y < 41 && x >= 30 && x < 40 &&
                     abs(y - 30) <= x - 29)
                color = 0xf6f5ff;
            XPutPixel(image, left + x, y, color);
        }
    }
}

static void x11_button_span(void *surface,int x,int y,int width,unsigned color)
{
    XImage *image=surface;
    for (int i=0;i<width;++i) XPutPixel(image,x+i,y,color);
}

static bool write_pixels(int fb, const char *data, size_t size, off_t offset)
{
    while (size) {
        ssize_t written = pwrite(fb, data, size, offset);
        if (written < 0 && errno == EINTR) continue;
        if (written <= 0) return false;
        data += written;
        size -= (size_t)written;
        offset += written;
    }
    return true;
}

struct scanout {
    const char *pixels;
    size_t stride;
    void *mapping;
    size_t length;
};

/* Xvfb publishes an XWD header in network order followed by the color table
 * and native-order pixels. Its mmap buffer updates as SDL presents frames.
 */
static bool open_scanout(struct scanout *out, unsigned width, unsigned height) {
    int fd = open("/tmp/scanout/Xvfb_screen0", O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if (fd < 0) return false;
    XWDFileHeader header;
    struct stat info;
    bool valid = fstat(fd,&info)==0 && read_exact_at(fd,&header,sizeof header,0)
        && ntohl(header.file_version)==XWD_FILE_VERSION && ntohl(header.pixmap_format)==ZPixmap
        && ntohl(header.pixmap_width)==width && ntohl(header.pixmap_height)==height
        && ntohl(header.bits_per_pixel)==32 && ntohl(header.byte_order)==LSBFirst
        && ntohl(header.red_mask)==0xff0000 && ntohl(header.green_mask)==0xff00
        && ntohl(header.blue_mask)==0xff;
    if (valid) {
        uint64_t offset = ntohl(header.header_size) + (uint64_t)ntohl(header.ncolors)*sz_XWDColor;
        size_t stride = ntohl(header.bytes_per_line);
        uint64_t end = offset+(uint64_t)height*stride;
        valid = offset>=sizeof header && stride>=(uint64_t)width*4 && end<=SIZE_MAX && end<=(uint64_t)info.st_size;
        if (valid) {
            out->mapping=mmap(NULL,(size_t)end,PROT_READ,MAP_SHARED,fd,0);
            valid=out->mapping!=MAP_FAILED;
            if (valid) {
                out->length=(size_t)end;
                out->pixels=(const char *)out->mapping+(size_t)offset;
                out->stride=stride;
            }
        }
    }
    close(fd);
    return valid;
}

static bool direct_guest_frame(bool guest, bool video, const char *mapped, const char *pixels,
                               bool overlay, bool cursor) {
    return guest && !video && mapped && pixels && !overlay && !cursor;
}

static bool present_frame(int fb, char *mapped, const char *pixels, size_t stride,
                          const struct fb_var_screeninfo *var, const struct fb_fix_screeninfo *fix) {
    size_t row = (size_t)var->xres * 4;
    off_t base = (off_t)var->yoffset*fix->line_length+(off_t)var->xoffset*4;
    if (mapped) {
        if (fix->line_length == row && stride == row)
            memcpy(mapped + base, pixels, row * var->yres);
        else for (unsigned y=0; y<var->yres; ++y)
            memcpy(mapped + base + (size_t)y*fix->line_length, pixels + (size_t)y*stride, row);
        return true;
    }
    if (fix->line_length == row && stride == row)
        return write_pixels(fb, pixels, row * var->yres, base);
    for (unsigned y=0; y<var->yres; ++y)
        if (!write_pixels(fb, pixels+y*stride, row, base+(off_t)y*fix->line_length)) return false;
    return true;
}
static void draw_cursor(XImage *image, int mx, int my) {
    for (int y=0; y<DIAMOND_ARROW_HEIGHT && my+y<image->height; ++y)
        for (int x=0; diamond_arrow[y][x] && mx+x<image->width; ++x)
            if (diamond_arrow[y][x]!=' ')
                XPutPixel(image,mx+x,my+y,diamond_arrow[y][x]=='#' ? 0 : 0xffffff);
}
static void on_resume(int signal_number) {
    (void)signal_number;
    resumed=1;
}
static int bind_path(const char *source, const char *target, unsigned long flags) {
    if (mount(source,target,NULL,MS_BIND|flags,NULL)<0) return -1;
    return 0;
}
static int copy_file(const char *source, const char *target) {
    FILE *input = fopen(source, "rb");
    if (!input) return -1;
    FILE *output = fopen(target, "wb");
    int result = -1;
    if (output) {
        char buffer[4096];
        size_t size;
        while ((size = fread(buffer, 1, sizeof buffer, input)) > 0) {
            if (fwrite(buffer, 1, size, output) != size) break;
        }
        if (size == 0 && !ferror(input)) result = 0;
        if (fclose(output) < 0) result = -1;
    }
    int error = errno;
    fclose(input);
    errno = error;
    return result;
}
/* The preferences service has already verified the internal userdata layout.
 * Settings/history and credentials are separate private mounts. */
static void bind_xbox_profile(void) {
    if (access("/run/diamond-preferences-ready",F_OK)!=0) return;
    int parent=open("/run/diamond-userdata/diamond",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (parent<0) return;
    struct stat info, run, profile;
    if (fstat(parent,&info) || stat("/run",&run) || info.st_dev==run.st_dev ||
        info.st_uid!=0 || (info.st_mode&077)!=0) {close(parent);return;}
    if (mkdirat(parent,"xbox-profile",0700)<0 && errno!=EEXIST) {close(parent);return;}
    int dir=openat(parent,"xbox-profile",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    close(parent);
    if (dir<0) return;
    if (fstat(dir,&profile) || profile.st_dev!=info.st_dev ||
        (profile.st_uid!=0 && profile.st_uid!=65534) || (profile.st_mode&077)!=0 ||
        fchown(dir,65534,65534) || fchmod(dir,0700)) {close(dir);return;}
    char source[64];snprintf(source,sizeof source,"/proc/self/fd/%d",dir);
    if (bind_path(source,ROOT "/tmp/home",0)==0) {
        if (mount(NULL,ROOT "/tmp/home",NULL,MS_BIND|MS_REMOUNT|MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL)<0) {
            int error=errno;
            if (umount2(ROOT "/tmp/home",MNT_DETACH)<0) {perror("Xbox profile detach");exit(1);}
            errno=error;perror("Xbox profile protection");
        } else {fprintf(stderr,"Xbox: internal settings and catalog profile mounted\n");}
    } else {perror("Xbox profile mount");}
    close(dir);
}

/* Only the local, managed FAT volume is an inbox. Never bind the whole
 * share, private profiles or a folder from a debug launch. A missing inbox
 * must not prevent the user opening an already installed application. */
static int bind_app_inbox(const char *name) {
    if (access("/storage-local",F_OK) || !access("/storage-exported",F_OK) ||
        !access("/storage-cancel",F_OK)) return 0;
    int root = open("/share",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (root < 0) return 0;
    struct stat st;
    struct statfs fs;
    int result = 0;
    if (!fstat(root,&st) && major(st.st_dev)==7 && !fstatfs(root,&fs) && fs.f_type==MSDOS_SUPER_MAGIC) {
        const char *target = !strcmp(name,"windows") ? ROOT DIAMOND_WIN_PUBLIC : ROOT "/tmp/DIAMOND";
        if (mkdir(target,0755) && errno!=EEXIST) result = -1;
        else result=diamond_bind_inbox(root,target,name,false);
    }
    close(root);
    return result;
}

static int enter_runtime(bool browser, bool xbox, bool android, bool box86, bool virtua, bool camera, bool neogeo, bool debug_app, int library_fd, int windows_fd, int *media_fd, const char *media_path, const char *selected_path, bool stream, int apk_fd, const char *guest_source) {
    if (unshare(CLONE_NEWNS|CLONE_NEWIPC)<0 ||
        mount(NULL,"/",NULL,MS_REC | (browser ? MS_SLAVE : MS_PRIVATE),NULL)<0) return -1;
    if (browser) {
        char profile[128];
        snprintf(profile,sizeof profile,ROOT "%s/diamond-profile",browser_dir);
        if (bind_path("/opt/diamond/volumes", ROOT "/volumes", MS_REC)<0 ||
            bind_path("/opt/diamond/browser-profile", profile, 0)<0 ||
            mount(NULL, profile, NULL,
                  MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NOSUID|MS_NODEV|MS_NOEXEC, NULL)<0) return -1;
        if (umount2("/share", MNT_DETACH)<0 && errno!=EINVAL && errno!=ENOENT) return -1;
    }
    if (mount("tmpfs",ROOT "/tmp","tmpfs",MS_NOSUID|MS_NODEV,"mode=1777,size=128m")<0) return -1;
    // Expose just the dashboard's reply socket to the Android runtime.
    if ((android || unified || apk_fd >= 0) && !access("/run/diamond-alerts/android", F_OK)) {
        const char *dir = ROOT "/tmp/diamond-alerts";
        if (mkdir(dir,0755) || bind_path("/run/diamond-alerts",dir,0) ||
            mount(NULL,dir,NULL,MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL))
            return -1;
    }
    bool windows = box86 && !access(ROOT "/usr/bin/diamond-windows",X_OK);
    if ((windows_fd >= 0 || windows) && wine32_prepare_runtime() < 0) {
        int error = errno;
        fprintf(stderr, "Cannot mount trusted Windows runtime read-only: %s\n", strerror(error));
        errno = error;
        return -1;
    }
    if (windows_fd>=0 || (windows && getenv("DIAMOND_LAUNCH_ENTRY")))
        diamond_prefetch_windows(ROOT);
    if (mount("tmpfs",ROOT "/dev","tmpfs",MS_NOSUID,"mode=0755,size=1m")<0) return -1;
    bool graphics_app = !unified && (browser || xbox || android || box86 || virtua || neogeo || debug_app);
    if (books) {
        books_card(ROOT "/tmp/books-sd", ROOT "/tmp/diamond-sd-mount");
        books_volume("/share", ROOT "/tmp/books-share", false, false);
        books_volume("/run/diamond-userdata/diamond", ROOT "/tmp/books-state", true, true);
    }
    if (neogeo && !diamond_bind_sd_environment(ROOT "/tmp/diamond-neogeo",
            ROOT "/tmp/diamond-sd-mount", 65534, "NeoGeo"))
        setenv("DIAMOND_NEOGEO_SD", "1", 1);
    if (camera) {
        (void)diamond_camera_nodes(ROOT,65534);
        if (diamond_camera_sd(ROOT,65534))
            (void)setenv("DIAMOND_CAMERA_OUTPUT","/tmp/diamond-camera",1);
    }
    if (!unified && (graphics_app || !access("/dev/dri/renderD128",F_OK))) {
        for (int retry=0;graphics_app && retry<20 && access("/app-gpu-request",F_OK)==0 &&
             access("/dev/dri/renderD128",F_OK)!=0;++retry) usleep(50000);
        for (int i=128; i<144; ++i) {
            char node[64], target[128], driver[128], link[PATH_MAX];
            snprintf(node,sizeof node,"/dev/dri/renderD%d",i);
            snprintf(driver,sizeof driver,"/sys/class/drm/renderD%d/device/driver",i);
            ssize_t n=readlink(driver,link,sizeof link-1);
            if (n<=0) continue;
            link[n]=0;
            const char *leaf=strrchr(link,'/');
            if (!leaf || strcmp(leaf,"/lima")) continue;
            struct stat st;
            if (stat(node,&st) || !S_ISCHR(st.st_mode) || major(st.st_rdev)!=226) continue;
            snprintf(target,sizeof target,ROOT "%s",node);
            if (mkdir(ROOT "/dev/dri",0755)==0 && mknod(target,S_IFCHR|0660,st.st_rdev)==0 &&
                chown(target,0,65534)==0 && chmod(target,0660)==0 &&
                mount("sysfs",ROOT "/sys","sysfs",MS_RDONLY|MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL)==0)
                strcpy(render_node,node);
            break;
        }
    }
    const char *nodes[]={"null","zero","random","urandom"};
    for (unsigned i=0;i<sizeof nodes/sizeof nodes[0];i++) {
        char source[128],target[256];
        snprintf(source,sizeof source,"/dev/%s",nodes[i]);
        snprintf(target,sizeof target,ROOT "/dev/%s",nodes[i]);
        int fd=open(target,O_WRONLY|O_CREAT,0666);
        if (fd<0) return -1;
        close(fd);
        if (bind_path(source,target,0)<0) return -1;
    }
    DIR *sound = opendir("/dev/snd");
    if (sound) {
        if (mkdir(ROOT "/dev/snd",0755)<0) { closedir(sound); return -1; }
        struct dirent *entry;
        while ((entry=readdir(sound))) {
            char source[512],target[512];
            struct stat info;
            snprintf(source,sizeof source,"/dev/snd/%s",entry->d_name);
            snprintf(target,sizeof target,ROOT "/dev/snd/%s",entry->d_name);
            if (stat(source,&info)==0 && S_ISCHR(info.st_mode)) {
                if (mknod(target,S_IFCHR|0660,info.st_rdev)<0 || chown(target,0,65534)<0 || chmod(target,0660)<0) {
                    closedir(sound); return -1;
                }
            }
        }
        closedir(sound);
    }
    if (mkdir(ROOT "/dev/shm",01777)<0 ||
        mount("tmpfs",ROOT "/dev/shm","tmpfs",MS_NOSUID|MS_NODEV,"mode=1777,size=32m")<0) return -1;
    if (mkdir(ROOT "/tmp/home",0700)<0 || chown(ROOT "/tmp/home",65534,65534)<0) return -1;
    if (box86 && !windows) { errno=ENOENT; return -1; }
    if (windows || unified) {
        if (diamond_windows_volumes(ROOT DIAMOND_WIN_VOLUMES)) return -1;
        const char *entry=windows ? getenv("DIAMOND_LAUNCH_ENTRY") : NULL;
        if (entry) {
            if (bind_windows_entry(ROOT WINDOWS_MOUNT,entry,&windows_lease)) return -1;
        } else bind_app_views(ROOT WINDOWS_MOUNT,unified ? ROOT VIRTUA_MOUNT : NULL);
    }
    if (unified || windows || android || virtua) {
        const struct diamond_sd_profile profiles[]=DIAMOND_COLLECTION_PROFILES(ROOT);
        const struct diamond_sd_profile inboxes[]=DIAMOND_COLLECTION_INBOXES(ROOT,"SD");
        size_t first=windows ? 2 : android ? 1 : 0, count=unified ? 3 : 1;
        size_t public_count=apk_fd>=0 ? 0 : count;
        if ((public_count && !windows && mkdir(ROOT "/tmp/SD",0755)) ||
            ((windows || unified) && mkdir(ROOT DIAMOND_WIN_SD,0755)) ||
            diamond_bind_sd_library(ROOT "/tmp/diamond-sd-mount",65534,profiles+first,count,
                                    inboxes+first,public_count)) {
            fprintf(stderr,"Cannot open %s SD profile: %s\n",inboxes[first].name,strerror(errno));
            return -1;
        }
        for (size_t i=first; i<first+public_count; ++i)
            if (bind_app_inbox(inboxes[i].name)) return -1;
    }
    if (apk_fd >= 0 && diamond_debug_apk_mount(apk_fd, guest_source, ROOT)) return -1;
    if (windows_fd >= 0 && diamond_bind_sd_environment(ROOT DIAMOND_WIN_HOME,
            ROOT "/tmp/diamond-sd-mount",65534,".diamond-windows")) return -1;
    if (xbox) {
        bind_xbox_profile();
        if (mkdir(ROOT "/tmp/xbox-credentials",0700)<0) return -1;
        if (access("/run/diamond-preferences-ready",F_OK)==0)
            xbox_credentials=diamond_bind_xbox_credentials("/run/diamond-userdata/diamond",ROOT "/tmp/xbox-credentials",65534,true);
        fprintf(stderr,"Xbox: %s\n",xbox_credentials?"private internal credential storage ready":"verified credential storage unavailable; temporary sign-in only");
    }
    if (browser) {
        const char *const private_dirs[][2] = {
            {"/usb/storage/browser-cache", ROOT "/tmp/home/cache"},
            {access("/usb/diamond-apps.marker", F_OK)==0 ? "/run/diamond-userdata/diamond/firefox-profile" : "/usb/storage/firefox-profile", ROOT "/tmp/home/profile"},
        };
        for (unsigned i=0; i<2; ++i) {
            const char *backing=private_dirs[i][0], *target=private_dirs[i][1];
            if (mkdir(target,0700)<0 || chown(target,65534,65534)<0) return -1;
            if (mkdir(backing,0700)<0 && errno!=EEXIST) continue;
            int dir=open(backing,O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
            if (dir<0) continue;
            char source[48];
            snprintf(source,sizeof source,"/proc/self/fd/%d",dir);
            if (!fchown(dir,65534,65534) && !fchmod(dir,0700) && !bind_path(source,target,0) &&
                mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL)<0) {
                close(dir);return -1;
            }
            close(dir);
        }
    }
    if (mkdir(ROOT "/tmp/runtime",0700)<0 || chown(ROOT "/tmp/runtime",65534,65534)<0) return -1;
    if (virtual_devices>=0) {
        if (mkdir(ROOT "/dev/input",0755)<0 || setenv("SDL_JOYSTICK_DISABLE_UDEV","1",1)<0) return -1;
    }
    if (xbox) {
        if (!*render_node && mount("sysfs",ROOT "/sys","sysfs",MS_RDONLY|MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL)<0) return -1;
        if (setenv("GILRS_DISABLE_UDEV","1",1)<0) return -1;
    }
    if (debug_app && apk_fd < 0) {
        if (windows_fd >= 0) {
            const char *game = ROOT "/tmp/game";
            /* Only the pinned Windows view can accept installer output. */
            if (mkdir(game,0755) || diamond_debug_guest_bind(windows_fd,guest_source,game,false) ||
                mount(NULL,game,NULL,MS_BIND|MS_REMOUNT|MS_NODEV|MS_NOSUID,NULL)) return -1;
        } else if (library_fd >= 0) {
            char source[64], path[PATH_MAX];
            struct stat before, after;
            snprintf(source,sizeof source,"/proc/self/fd/%d",library_fd);
            ssize_t n=readlink(source,path,sizeof path-1);
            if (n<=0 || (size_t)n>=sizeof path-1 || fstat(library_fd,&before)<0) return -1;
            path[n]=0;
            int local=open(path,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
            if (local<0 || fstat(local,&after)<0) return -1;
            if (before.st_dev!=after.st_dev || before.st_ino!=after.st_ino) { errno=ESTALE; return -1; }
            snprintf(source,sizeof source,"/proc/self/fd/%d",local);
            if (mkdir(ROOT "/tmp/game",0755)<0 || bind_path(source,ROOT "/tmp/game",0)<0 ||
                mount(NULL,ROOT "/tmp/game",NULL,MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NOSUID|MS_NODEV,NULL)<0) return -1;
            close(local);
            close(library_fd);
        } else {
            const char *installed=ROOT "/opt/diamond-debug";
            if (bind_path(DEBUG_APPS,installed,0)<0 ||
                mount(NULL,installed,NULL,MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NOSUID|MS_NODEV,NULL)<0) return -1;
        }
        const char *exchange = ROOT "/tmp/bridge-files";
        if (mkdir(exchange, 0755)) return -1;
        if ((library_fd < 0 && windows_fd < 0) || access(DEBUG_FILES,F_OK)==0) {
            if (bind_path(DEBUG_FILES, exchange, 0) ||
                mount(NULL, exchange, NULL, MS_BIND|MS_REMOUNT|MS_NOSUID|MS_NODEV|MS_NOEXEC, NULL)) return -1;
        }
    } else if (!browser && !xbox && !android && !box86 && !virtua && !camera && !neogeo && !books) {
        const char *player = "/opt/diamond/bin/music-player";
        if (!access(player, X_OK)) {
            const char *target = ROOT "/tmp/diamond-music";
            int fd = open(target, O_CREAT|O_EXCL|O_WRONLY|O_CLOEXEC, 0755);
            if (fd < 0) return -1;
            close(fd);
            if (bind_path(player,target,0) < 0 ||
                mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NOSUID|MS_NODEV,NULL) < 0) return -1;
        }
        if (*media_fd >= 0) {
            char source[64], target[PATH_MAX];
            if (mkdir(ROOT "/tmp/media",0755)<0) return -1;
            if (snprintf(target,sizeof target,ROOT "%s",media_path) >= (int)sizeof target) { errno=ENAMETOOLONG; return -1; }
            struct stat st;
            if (fstat(*media_fd,&st)<0) return -1;
            if (st.st_nlink) {
                /* The inherited descriptor pins a mount in the dashboard's namespace.
                 * Bind its counterpart in our cloned namespace. Keep the original open
                 * until both inode identities match, including across drive replacement. */
                int local = open(selected_path,O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);
                if (local<0) { perror("Open selected media in player namespace"); return -1; }
                struct stat current;
                if (fstat(local,&current)<0) return -1;
                if (st.st_dev != current.st_dev || st.st_ino != current.st_ino) { errno=ESTALE; return -1; }
                snprintf(source,sizeof source,"/proc/self/fd/%d",local);
                int placeholder = open(target,O_CREAT|O_EXCL|O_RDONLY|O_CLOEXEC,0444);
                if (placeholder<0) return -1;
                close(placeholder);
                if (bind_path(source,target,0)<0 ||
                    mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL)<0) {
                    perror("Bind selected media read-only"); return -1;
                }
                close(local);
                close(*media_fd);
                *media_fd = -1;
            } else {
                snprintf(source,sizeof source,"/proc/self/fd/%d",*media_fd);
                if (symlink(source,target)<0) return -1;
            }
        } else if (!stream) {
            if (bind_path("/share",ROOT "/share",0)<0) return -1;
            if (mount(NULL,ROOT "/share",NULL,MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NOSUID|MS_NODEV,NULL)<0) return -1;
        }
    }
    if (mount("proc",ROOT "/proc","proc",MS_NOSUID|MS_NODEV|MS_NOEXEC,"hidepid=2")<0) return -1;
    int etc = open("/etc", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    int dns = prepare_resolver(etc, ROOT "/tmp/resolv.conf", ROOT "/etc/resolv.conf");
    if (etc >= 0) close(etc);
    if (dns < 0) { perror("App resolver"); return -1; }
    if (chroot(ROOT)<0 || chdir(browser ? browser_dir : (debug_app || xbox || android || box86 || virtua || camera || neogeo || books) ? "/tmp/home" : "/share")<0) return -1;
    setenv("HOME","/tmp/home",1); setenv("TMPDIR","/tmp",1);
    setenv("LANG","C",1); setenv("LC_ALL","C",1);
    setenv("PATH","/usr/bin:/bin",1);
    setenv("XDG_RUNTIME_DIR","/tmp/runtime",1); setenv("XDG_CACHE_HOME","/tmp",1);
    setenv("FONTCONFIG_PATH","/etc/fonts",1);
    setenv("SDL_AUDIODRIVER",access("/dev/snd/pcmC0D0p",F_OK)==0 ? "alsa" : "dummy",1);
    setenv("SDL_VIDEODRIVER","x11",1);
    setenv("SDL_RENDER_DRIVER","software",1);
    setenv("LIBGL_ALWAYS_SOFTWARE","1",1);

    setenv("LD_LIBRARY_PATH","/lib/arm-linux-gnueabihf",1);
    return 0;
}
static void key(Display *display, KeySym symbol, bool pressed) {
    KeyCode code=XKeysymToKeycode(display,symbol);
    if (code) XTestFakeKeyEvent(display,code,pressed,CurrentTime);
}
static void tap(Display *display, KeySym symbol) {
    key(display,symbol,true); key(display,symbol,false);
}
struct InputDevice {
    int fd;
    char name[64];
    ino_t host_inode;
    dev_t host_rdev;
    bool pad, published, keyboard, management_key, primary, stream;
    unsigned meta;
    float x, y;
    KeySym direction;
    uint64_t repeat_at;
    struct input_absinfo axes[2];
    struct app_input_proxy proxy;
    unsigned long blocked_keys[INPUT_WORDS(KEY_CNT)];
    bool blocked_axes[ABS_CNT];
};

static float stick_value(const struct input_absinfo *axis, int value) {
    float center = ((float)axis->minimum + axis->maximum) * 0.5f;
    float half = ((float)axis->maximum - axis->minimum) * 0.5f;
    if (half <= 0) return 0;
    float normalized = (value - center) / half;
    if (normalized > 1) normalized = 1;
    if (normalized < -1) normalized = -1;
    if (normalized > 0.18f) return (normalized - 0.18f) / 0.82f;
    if (normalized < -0.18f) return (normalized + 0.18f) / 0.82f;
    return 0;
}

static void close_input(struct InputDevice *input, int gamepads) {
    if (input->published) {
        proxy_close(&input->proxy);
        unlinkat(gamepads, input->name, 0);
    }
    close(input->fd);
}

#include "app-player.h"

static void sync_keyboard(struct InputDevice *input) {
    unsigned long keys[INPUT_WORDS(KEY_CNT)] = {0};
    ioctl(input->fd,EVIOCGKEY(sizeof keys),keys);
    input->meta = (unsigned)input_bit(keys,KEY_LEFTMETA) | ((unsigned)input_bit(keys,KEY_RIGHTMETA)<<1);
    input->management_key = input->meta && input_bit(keys,KEY_M);
}

// Closing a newly probed evdev client can wait for an RCU grace period.
// Never reopen the rejected devices (including our own virtual pads) on
// every scan. Watch the host directory before entering the guest namespace.
static int watch_inputs(const char *directory) {
    int fd = inotify_init1(IN_NONBLOCK | IN_CLOEXEC);
    if (fd >= 0 && inotify_add_watch(fd, directory, IN_CREATE | IN_DELETE |
            IN_MOVED_TO | IN_MOVED_FROM | IN_ATTRIB | IN_MOVE_SELF | IN_DELETE_SELF) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

static bool inputs_changed(int *watch) {
    if (*watch < 0) return true; // Retain periodic discovery on older kernels.
    char events[4096] __attribute__((aligned(__alignof__(struct inotify_event))));
    ssize_t n = read(*watch, events, sizeof events);
    if (n < 0 && (errno == EAGAIN || errno == EINTR)) return false;
    if (n > 0) {
        for (ssize_t pos = 0; pos < n;) {
            const struct inotify_event *e = (const void *)(events + pos);
            if (e->mask & (IN_IGNORED | IN_DELETE_SELF | IN_MOVE_SELF | IN_UNMOUNT)) {
                close(*watch);
                *watch = -1;
                break;
            }
            pos += sizeof *e + e->len;
        }
    } else {
        close(*watch);
        *watch = -1;
    }
    return true; // Includes queue overflow. Reconcile against the pinned directory.
}

/* Only the supervisor retains host input. Games see brokered virtual pads;
 * Browser and media use the X11 translator. Both paths share the alert gate. */
static unsigned refresh_inputs(int directory, int gamepads, struct InputDevice *inputs, unsigned count, bool *retry) {
    *retry = false;
    if (directory < 0) return count;
    for (unsigned i = 0; i < count;) {
        struct stat current;
        if (fstatat(directory, inputs[i].name, &current, AT_SYMLINK_NOFOLLOW) < 0 ||
            current.st_ino != inputs[i].host_inode || current.st_rdev != inputs[i].host_rdev) {
            if (inputs[i].stream) player_release(inputs,count,i);
            close_input(&inputs[i], gamepads);
            inputs[i] = inputs[--count];
        } else ++i;
    }
    int scan = openat(directory, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (scan < 0) { *retry = true; return count; }
    DIR *dir = fdopendir(scan);
    if (!dir) { *retry = true; close(scan); return count; }
    struct dirent *entry;
    while (count < 32 && (entry = readdir(dir))) {
        const char *name = entry->d_name;
        if (strncmp(name, "event", 5) || !name[5] || name[5 + strspn(name + 5, "0123456789")] ||
            strlen(name) >= sizeof inputs[0].name) continue;
        bool known = false;
        for (unsigned i = 0; i < count; i++)
            if (!strcmp(inputs[i].name, entry->d_name)) known = true;
        if (known) continue;
        int fd = openat(directory, name, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
        if (fd < 0) { *retry = true; continue; }
        struct stat host;
        if (fstat(fd, &host) < 0 || !S_ISCHR(host.st_mode)) {
            close(fd);
            continue;
        }
        struct InputDevice device = { .fd = fd, .host_inode = host.st_ino, .host_rdev = host.st_rdev, .proxy={.fd=-1} };
        struct input_id id;
        unsigned long keys[INPUT_WORDS(KEY_CNT)] = {0};
        if (ioctl(fd,EVIOCGID,&id) < 0) { *retry = true; close(fd); continue; }
        if (id.bustype == BUS_VIRTUAL) { close(fd); continue; }
        device.keyboard = id.bustype == BUS_USB &&
            ioctl(fd,EVIOCGBIT(EV_KEY,sizeof keys),keys) >= 0 &&
            (input_bit(keys,KEY_A) || input_bit(keys,KEY_ENTER) || input_bit(keys,KEY_KPENTER) ||
             input_bit(keys,KEY_TAB) || input_bit(keys,KEY_ESC) || input_bit(keys,KEY_M));
        strcpy(device.name, name);
        if (device.keyboard) {
            sync_keyboard(&device);
            inputs[count++] = device;
            continue;
        }
        char hardware[128] = {0};
        (void)ioctl(fd, EVIOCGNAME(sizeof hardware-1), hardware);
        bool builtin = id.bustype == BUS_HOST && id.vendor == 0x2454 && id.product == 0x6500;
        bool remote = id.bustype == BUS_USB && !id.vendor && !id.product &&
                      id.version == 1 && !strcmp(hardware, "Diamond Stream gamepad");
        if (gamepads >= 0 && app_gamepad(fd)) {
            if (remote) {
                if (!player_stream_source(&device.proxy,fd)) { close(fd); continue; }
                device.stream=true;
            } else {
                if(proxy_open(&device.proxy,fd,host_devices,virtual_devices,gamepads,name)<0) {
                    *retry = true;
                    perror("Managed game controller unavailable (uinput required)");close(fd);continue;
                }
                device.published=true;
                device.primary=builtin;
            }
        }
        if ((builtin || remote) &&
            ioctl(fd, EVIOCGABS(ABS_X), &device.axes[0]) >= 0 &&
            ioctl(fd, EVIOCGABS(ABS_Y), &device.axes[1]) >= 0) {
            device.pad = true;
            device.x = stick_value(&device.axes[0], device.axes[0].value);
            device.y = stick_value(&device.axes[1], device.axes[1].value);
        }
        inputs[count++] = device;
    }
    closedir(dir);
    return count;
}

struct AppPointer {
    int x, y;
    uint64_t until;
};

static void pointer_activity(struct AppPointer *pointer, uint64_t now) {
    pointer->until = now + 3500;
}

static bool pointer_changed(bool visible, bool previous, int x, int y, int last_x, int last_y) {
    // Hiding needs one clean copy even if the application has stopped drawing.
    return visible != previous || (visible && (x != last_x || y != last_y));
}

static void move_pointer(Display *display, struct AppPointer *pointer, int width, int height, uint64_t now) {
    if (pointer->x < 0) pointer->x = 0;
    if (pointer->y < 0) pointer->y = 0;
    if (pointer->x >= width) pointer->x = width - 1;
    if (pointer->y >= height) pointer->y = height - 1;
    pointer_activity(pointer, now);
    XTestFakeMotionEvent(display, 0, pointer->x, pointer->y, CurrentTime);
}

static KeySym selection_step(struct InputDevice *pad, uint64_t now) {
    float x = pad->x, y = pad->y;
    float ax = x < 0 ? -x : x, ay = y < 0 ? -y : y;
    KeySym next = NoSymbol;
    // Hysteresis prevents tiny diagonal fluctuations from switching rows.
    if (ax >= .45f || ay >= .45f) {
        bool horizontal = pad->direction == XK_Left || pad->direction == XK_Right;
        if (ax > ay + .12f || ay > ax + .12f || !pad->direction) horizontal = ax >= ay;
        next = horizontal ? (x < 0 ? XK_Left : XK_Right) : (y < 0 ? XK_Up : XK_Down);
    } else if (ax > .25f || ay > .25f) {
        return NoSymbol;
    }
    if (next != pad->direction) {
        pad->direction = next;
        pad->repeat_at = now + 360;
        return next;
    }
    if (!next || now < pad->repeat_at) return NoSymbol;
    pad->repeat_at = now + 120;
    return next;
}

static void forward_key(Display *display, struct InputDevice *input, struct input_event event) {
    if (event.code == KEY_LEFTMETA || event.code == KEY_RIGHTMETA) {
        unsigned bit = event.code == KEY_LEFTMETA ? 1 : 2;
        if (event.value) input->meta |= bit; else input->meta &= ~bit;
    }
    if (event.code == KEY_M) {
        if (event.value == 1) input->management_key = input->meta != 0;
        if (input->management_key) {
            if (!event.value) input->management_key=false;
            return;
        }
    }
    // Xvfb uses evdev keycodes plus the X11 minimum keycode offset.
    if (event.code && event.code <= 247)
        XTestFakeKeyEvent(display,event.code+8,event.value!=0,CurrentTime);
}

// A launcher and its guest can share X11. Never synthesize a Delete key
// into the active game, Wine desktop or Android text field.
static int launcher_buttons = -1;
static uint64_t launcher_removal_until;

static void send_input(Display *display, struct InputDevice *inputs, unsigned count, bool captured,
                       struct AppPointer *pointer, bool selecting, bool keyboards_only, bool android_pointer,
                       int width, int height, float dt, uint64_t now) {
    struct input_event event;
    for(unsigned i=0;i<count;i++) for(unsigned n=0;n<256 && read(inputs[i].fd,&event,sizeof event)==sizeof event;n++) {
        if(inputs[i].published || inputs[i].stream) {
            player_event(inputs,count,i,&event,captured || selecting || keyboard_open);
            /* Launchers use selection and pointer input. Native games only
             * consume the private controller. Keep Android touch available. */
            if(keyboards_only || !inputs[i].pad)continue;
        }
        if(event.type==EV_KEY&&event.code<KEY_CNT) {
            if(captured){proxy_bit(inputs[i].blocked_keys,event.code,event.value!=0);continue;}
            if(input_bit(inputs[i].blocked_keys,event.code)) {
                if(!event.value)proxy_bit(inputs[i].blocked_keys,event.code,false);
                continue;
            }
        }
        if(event.type==EV_ABS && (event.code==ABS_HAT0X || event.code==ABS_HAT0Y)) {
            if(captured){inputs[i].blocked_axes[event.code]=event.value!=0;continue;}
            if(inputs[i].blocked_axes[event.code]){if(!event.value)inputs[i].blocked_axes[event.code]=false;continue;}
        }
        if(event.type==EV_ABS&&event.code<ABS_CNT&&inputs[i].pad) {
            unsigned axis=event.code==ABS_X?0:1;
            if(event.code==ABS_X||event.code==ABS_Y) {
                bool neutral=stick_value(&inputs[i].axes[axis],event.value)==0;
                if(captured){inputs[i].blocked_axes[event.code]=!neutral;continue;}
                if(inputs[i].blocked_axes[event.code]){if(neutral)inputs[i].blocked_axes[event.code]=false;continue;}
            }
        }
        if(captured)continue;
        if (inputs[i].keyboard) {
            if (event.type==EV_KEY && event.code<BTN_MISC) { forward_key(display,&inputs[i],event); continue; }
            if (event.type==EV_SYN && event.code==SYN_DROPPED) sync_keyboard(&inputs[i]);
        }
        if (keyboards_only) continue;
        if (!pointer && event.type == EV_ABS && (event.code == ABS_HAT0X || event.code == ABS_HAT0Y)) {
            if (!event.value) continue;
            event.code = event.code == ABS_HAT0X ? (event.value < 0 ? KEY_LEFT : KEY_RIGHT)
                                                 : (event.value < 0 ? KEY_UP : KEY_DOWN);
            event.type = EV_KEY;
            event.value = 1;
        }
        if ((pointer || selecting) && event.type == EV_ABS && inputs[i].pad) {
            if (event.code == ABS_X) inputs[i].x = stick_value(&inputs[i].axes[0], event.value);
            if (event.code == ABS_Y) inputs[i].y = stick_value(&inputs[i].axes[1], event.value);
            continue;
        }
        if (pointer && event.type == EV_REL && event.value) {
            if (event.code == REL_X) pointer->x += event.value;
            if (event.code == REL_Y) pointer->y += event.value;
            if (event.code == REL_X || event.code == REL_Y)
                move_pointer(display, pointer, width, height, now);
            if (event.code == REL_WHEEL || event.code == REL_HWHEEL) {
                pointer_activity(pointer, now);
                unsigned button = event.code == REL_WHEEL ? (event.value > 0 ? 4 : 5) : (event.value > 0 ? 7 : 6);
                int steps = event.value > 0 ? event.value : -event.value;
                for (int j = 0; j < steps && j < 16; j++) {
                    XTestFakeButtonEvent(display, button, True, CurrentTime);
                    XTestFakeButtonEvent(display, button, False, CurrentTime);
                }
            }
            continue;
        }
        if(event.type!=EV_KEY || event.code==BTN_MODE || event.code==KEY_F12 || event.code==KEY_MENU || event.code==KEY_HOMEPAGE ||
           event.code==KEY_VOLUMEUP || event.code==KEY_VOLUMEDOWN || event.code==KEY_POWER) continue;
        if(event.code==BTN_DPAD_UP) event.code=KEY_UP;
        if(event.code==BTN_DPAD_DOWN) event.code=KEY_DOWN;
        if(event.code==BTN_DPAD_LEFT) event.code=KEY_LEFT;
        if(event.code==BTN_DPAD_RIGHT) event.code=KEY_RIGHT;
        if ((event.code==BTN_NORTH || event.code==BTN_WEST) && launcher_buttons>=0) {
            if (event.value==1 && (selecting || pointer)) {
                bool hovered=pointer && pointer->until>now;
                bool remove=event.code==BTN_WEST; /* Y confirms removal, X only arranges. */
                const char *action=remove ? (hovered ? "y" : "Y") : (hovered ? "P" : "S");
                if (send(launcher_buttons,action,1,MSG_NOSIGNAL)==1 && remove)
                    launcher_removal_until=now+60000;
            }
            continue;
        }
        if (dashboard_controls || selecting) {
            KeySym ks=NoSymbol;
            switch(event.code) {
              case KEY_UP:ks=XK_Up;break; case KEY_DOWN:ks=XK_Down;break;
              case KEY_LEFT:ks=XK_Left;break; case KEY_RIGHT:ks=XK_Right;break;
              case BTN_SOUTH:case BTN_START:case KEY_ENTER:ks=XK_Return;break;
              case BTN_EAST:case KEY_ESC:ks=XK_Escape;break;
              case KEY_SPACE:ks=XK_space;break;
              case BTN_WEST:if (selecting) ks=XK_y;else if (books) ks=XK_m;break;
              case BTN_NORTH:if (selecting) ks=XK_x;else if (books) ks=XK_n;break;
              case BTN_TL:if (books) ks=XK_minus;break;
              case BTN_TR:if (books) ks=XK_plus;break;
            }
            bool repeat = selecting && event.value == 2 && (ks==XK_Up || ks==XK_Down || ks==XK_Left || ks==XK_Right);
            if (ks!=NoSymbol && (event.value==1 || repeat)) tap(display,ks);
        } else if(pointer) {
            if (android_pointer && (event.code == BTN_EAST || event.code == KEY_BACK || event.code == KEY_ESC)) {
                if (event.value == 1) tap(display, XK_Escape);
                continue;
            }
            unsigned button = event.code == BTN_SOUTH || event.code == BTN_LEFT ? 1 :
                              event.code == BTN_EAST || event.code == BTN_RIGHT ? 3 :
                              event.code == BTN_MIDDLE ? 2 : 0;
            if (button) {
                if (event.value == 2) continue;
                pointer_activity(pointer, now);
                XTestFakeButtonEvent(display, button, event.value != 0, CurrentTime);
                if (button == 1 && !event.value) diamond_ime_click(&ime);
            } else if (event.code==BTN_START && event.value!=2) key(display,XK_Return,event.value!=0);
            else if (event.value==1 && (event.code==KEY_LEFT || event.code==KEY_RIGHT ||
                                      event.code==KEY_UP || event.code==KEY_DOWN)) {
                if (launcher_buttons>=0) pointer->until=0;
                tap(display,event.code==KEY_LEFT ? XK_Left : event.code==KEY_RIGHT ? XK_Right :
                            event.code==KEY_UP ? XK_Up : XK_Down);
            }
            else if(event.code==KEY_BACKSPACE) key(display,XK_BackSpace,event.value!=0);
            else if(event.code==KEY_ENTER) key(display,XK_Return,event.value!=0);
            else {
                static const KeySym letters[]={XK_q,XK_w,XK_e,XK_r,XK_t,XK_y,XK_u,XK_i,XK_o,XK_p};
                if(event.code>=KEY_Q && event.code<=KEY_P) key(display,letters[event.code-KEY_Q],event.value!=0);
                else if(event.code>=KEY_A && event.code<=KEY_L) {
                    static const KeySym row[]={XK_a,XK_s,XK_d,XK_f,XK_g,XK_h,XK_j,XK_k,XK_l};
                    key(display,row[event.code-KEY_A],event.value!=0);
                } else if(event.code>=KEY_Z && event.code<=KEY_M) {
                    static const KeySym row[]={XK_z,XK_x,XK_c,XK_v,XK_b,XK_n,XK_m};
                    key(display,row[event.code-KEY_Z],event.value!=0);
                } else if(event.code>=KEY_1 && event.code<=KEY_0) key(display,event.code==KEY_0?XK_0:XK_1+event.code-KEY_1,event.value!=0);
                else if(event.code==KEY_SPACE) key(display,XK_space,event.value!=0);
                else if(event.code==KEY_DOT) key(display,XK_period,event.value!=0);
                else if(event.code==KEY_SLASH) key(display,XK_slash,event.value!=0);
                else if(event.code==KEY_LEFTSHIFT || event.code==KEY_RIGHTSHIFT) key(display,XK_Shift_L,event.value!=0);
            }
        } else if(event.value==1) {
            int direction = event.code==KEY_LEFT || event.code==KEY_UP ? -1 :
                            event.code==KEY_RIGHT || event.code==KEY_DOWN ? 1 : 0;
            if (event.code==BTN_EAST || event.code==KEY_ESC) tap(display,XK_q);
            else if (direction && music_controls) tap(display,direction<0 ? XK_Left : XK_Right);
            else if (direction) {
                media_focus = (media_focus + direction + MEDIA_ACTIONS) % MEDIA_ACTIONS;
                controls_until = monotonic_ms() + 4000;
            } else if (event.code==BTN_SOUTH || event.code==BTN_START || event.code==KEY_ENTER || event.code==KEY_SPACE) {
                static const KeySym actions[MEDIA_ACTIONS] = { [PLAY_PAUSE]=XK_space,[BACKWARD]=XK_Left,[FORWARD]=XK_Right,[CLOSE]=XK_q };
                tap(display,music_controls ? XK_space : actions[media_focus]);
                if (!music_controls && media_focus==PLAY_PAUSE) media_paused = !media_paused;
                controls_until = monotonic_ms() + 4000;
            }
        }
    }
    if ((pointer || selecting) && !keyboards_only && !captured) {
        int dx = 0, dy = 0;
        for (unsigned i = 0; i < count; i++) if (inputs[i].pad) {
            if (selecting) {
                KeySym direction = selection_step(&inputs[i], now);
                if (direction != NoSymbol) tap(display, direction);
            } else {
                dx += (int)(inputs[i].x * dt * 260.f);
                dy += (int)(inputs[i].y * dt * 260.f);
            }
        }
        if (pointer && (dx || dy)) {
            pointer->x += dx;
            pointer->y += dy;
            move_pointer(display, pointer, width, height, now);
        }
    }
    XFlush(display);
}
static void type_text(Display *display,const char *line) {
    if (*line=='U') {
        key(display,XK_Control_L,true); tap(display,XK_l); key(display,XK_Control_L,false);
    }
    for (const unsigned char *p=(const unsigned char *)line+1;*p;p++) {
        KeySym symbol=*p;
        KeyCode code=XKeysymToKeycode(display,symbol);
        if (!code) continue;
        int count=0;
        KeySym *mapping=XGetKeyboardMapping(display,code,1,&count);
        bool shifted=mapping && count>1 && mapping[0]!=symbol && mapping[1]==symbol;
        if(mapping) XFree(mapping);
        if(shifted) key(display,XK_Shift_L,true);
        XTestFakeKeyEvent(display,code,True,CurrentTime);
        XTestFakeKeyEvent(display,code,False,CurrentTime);
        if(shifted) key(display,XK_Shift_L,false);
    }
    if (*line=='U') tap(display,XK_Return);
    XFlush(display);
}
static void capture_held_input(struct InputDevice *inputs,unsigned count)
{
    for(unsigned i=0;i<count;i++) {
        if(inputs[i].published || inputs[i].stream)proxy_capture(&inputs[i].proxy,inputs[i].fd);
        (void)ioctl(inputs[i].fd,EVIOCGKEY(sizeof inputs[i].blocked_keys),inputs[i].blocked_keys);
        for(unsigned code=ABS_HAT0X; code<=ABS_HAT0Y; ++code) {
            struct input_absinfo hat;
            if (ioctl(inputs[i].fd,EVIOCGABS(code),&hat)>=0)
                inputs[i].blocked_axes[code]=hat.value!=0;
        }
        if(inputs[i].pad)for(unsigned axis=0;axis<2;axis++) {
            unsigned code=axis?ABS_Y:ABS_X;struct input_absinfo current=inputs[i].axes[axis];
            (void)ioctl(inputs[i].fd,EVIOCGABS(code),&current);
            inputs[i].blocked_axes[code]=stick_value(&inputs[i].axes[axis],current.value)!=0;
        }
        inputs[i].x=inputs[i].y=0;
        inputs[i].direction=NoSymbol;
    }
}

// The launcher owns the write end. A child that needs pointer input
// temporarily takes over the display. Ignore unknown bytes; EOF returns to
// selection mode. Bound per-frame reads even if a guest writes continuously.
static bool launcher_mode(int *fd, bool *selecting) {
    if (*fd < 0) return false;
    char commands[64];
    ssize_t n = read(*fd, commands, sizeof commands);
    bool before = *selecting;
    if (n <= 0) {
        if (n < 0 && (errno == EINTR || errno == EAGAIN)) return false;
        close(*fd);
        *fd = -1;
        *selecting = true;
    }
    bool changed = before != *selecting;
    for (ssize_t i = 0; i < n; ++i) {
        if (commands[i] != 'P' && commands[i] != 'S') continue;
        bool next = commands[i] == 'S';
        if (*selecting != next) changed = true;
        *selecting = next;
    }
    return changed;
}
static void discard_input(Display *display, struct InputDevice *inputs, unsigned count) {
    struct input_event event;
    for (unsigned i=0; i<count; i++) {
        for (unsigned n=0; n<512 && read(inputs[i].fd,&event,sizeof event)==sizeof event; n++) {}
        if (inputs[i].published || inputs[i].stream) proxy_capture(&inputs[i].proxy,inputs[i].fd);
        if (inputs[i].keyboard) sync_keyboard(&inputs[i]);
        if (inputs[i].pad) {
            for (unsigned axis=0; axis<2; axis++) {
                if (ioctl(inputs[i].fd,EVIOCGABS(axis==0 ? ABS_X : ABS_Y),&inputs[i].axes[axis])>=0) {
                    float value=stick_value(&inputs[i].axes[axis],inputs[i].axes[axis].value);
                    if (axis==0) inputs[i].x=value; else inputs[i].y=value;
                }
            }
        }
    }
    if (!display) return;
    char keys[32];
    XQueryKeymap(display,keys);
    for (unsigned code=8; code<256; code++)
        if (keys[code/8] & (1u << (code%8))) XTestFakeKeyEvent(display,code,False,CurrentTime);
    for (unsigned button=1; button<=3; button++) XTestFakeButtonEvent(display,button,False,CurrentTime);
    XFlush(display);
}
/* The browser chrome publishes only the field type, never its contents.
 * The per-launch tmpfs is private to the application and its renderer. */
static void browser_keyboard_request(void) {
    const char *path = "/tmp/home/keyboard-request";
    int fd = open(path, O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return;
    struct stat info;
    char kind;
    bool valid = fstat(fd, &info) == 0 && S_ISREG(info.st_mode) &&
        info.st_size == 1 && info.st_uid == 65534 && read(fd, &kind, 1) == 1;
    close(fd);
    if (!valid || (kind != 'P' && kind != 'T')) { unlink(path); return; }
    char message[] = {'K', kind, '\n'};
    if (send(STDIN_FILENO, message, sizeof message, MSG_NOSIGNAL | MSG_DONTWAIT) == sizeof message)
        unlink(path);
}
enum control_status { CONTROL_READY, CONTROL_CLOSED, CONTROL_FAILED };

static enum control_status control_input(Display *display, pid_t app, struct InputDevice *inputs, unsigned count, bool *paused, int fb, bool has_frame) {
    static char line[258];
    static size_t length=0;
    char byte;
    ssize_t received;
    while((received=read(STDIN_FILENO,&byte,1))==1) {
        if(byte=='\n') {
            line[length]=0;
            if (length==1 && line[0]=='Q') return CONTROL_CLOSED;
            if (length==2 && line[0]=='!' && (line[1]=='E' || line[1]=='T') && launcher_buttons>=0) {
                (void)send(launcher_buttons,line[1]=='T' ? "T" : "F",1,MSG_NOSIGNAL|MSG_DONTWAIT);
            } else if (length==9 && (line[0]=='P' || line[0]=='R')) {
                bool pause=line[0]=='P';
                if (pause != *paused) {
                    if (pause) {
                        discard_input(display,inputs,count);
                        if (app <= 0 || kill(app,SIGSTOP)==0) {
                            if (flock(fb,LOCK_UN)<0) return CONTROL_FAILED;
                            *paused=true;
                        }
                    } else {
                        // The dashboard may still be finishing its last CPU frame.
                        // Wait briefly for exclusive scanout before resuming the app.
                        uint64_t deadline = monotonic_ms() + 1500;
                        while (has_frame && flock(fb,LOCK_EX|LOCK_NB)<0) {
                            if (errno != EWOULDBLOCK && errno != EINTR) return CONTROL_FAILED;
                            if (monotonic_ms() >= deadline) return CONTROL_FAILED;
                            usleep(5000);
                        }
                        if (app <= 0 || kill(app,SIGCONT)==0) {
                            *paused=false;
                            discard_input(display,inputs,count);
                        } else {
                            (void)flock(fb,LOCK_UN);
                        }
                    }
                }
                // Acknowledge only after the last scanout write has completed.
                if (pause==*paused) {
                    line[length]='\n';
                    (void)send(STDIN_FILENO,line,length+1,MSG_NOSIGNAL);
                }
            } else if(length==9&&(line[0]=='A'||line[0]=='I')&&strspn(line+1,"0123456789abcdef")==8) {
                unsigned sequence=(unsigned)strtoul(line+1,NULL,16);
                bool previous=notification_captured;
                if(update_notification(sequence)) {
                    // Informational cards composite without releasing held controls.
                    notification_captured=line[0]=='A' && notification_frame.bytes!=0;
                    if(notification_captured!=previous) {
                        discard_input(display,inputs,count);
                        capture_held_input(inputs,count);
                    }
                    notification_ack_pending=true;
                }
            } else if (length == 2 && line[0] == 'V' && line[1] >= '0' && line[1] <= '6') {
                volume_level = line[1] - '0';
                volume_until = monotonic_ms() + 2000;
            } else if (length && !*paused && !notification_captured && display && (app > 0 || ime.windows)) {
                if (length == 1 && line[0] == 'K' && keyboard_fd >= 0) {
                    if (!keyboard_open) discard_input(display,inputs,count);
                    keyboard_pending=true;
                } else if (length == 1 && line[0] == 'O') {
                    if (keyboard_open && browser_window)
                        XMoveResizeWindow(display,browser_window,0,0,browser_width,browser_height);
                    keyboard_open = false;
                    keyboard_pending=false;
                    free(keyboard_pixels);
                    keyboard_pixels=NULL;
                    discard_input(display,inputs,count);
                    unlink("/tmp/home/keyboard-request");
                } else if (length == 1 && line[0] == 'D') tap(display,XK_BackSpace);
                else if (length == 1 && line[0] == 'F') {
                    key(display,XK_Control_L,true); tap(display,XK_l); key(display,XK_Control_L,false);
                } else if (length == 1 && line[0] == 'E') tap(display,XK_Return);
                else if (line[0]=='U'||line[0]=='T') type_text(display,line);
                XFlush(display);
            }
            length=0;
        } else if(length<sizeof line-1) line[length++]=byte;
    }
    if (received==0) return CONTROL_CLOSED;
    if (errno==EAGAIN || errno==EWOULDBLOCK || errno==EINTR) return CONTROL_READY;
    return CONTROL_FAILED;
}
static int terminated(pid_t pid) { int status; return waitpid(pid,&status,WNOHANG)==pid; }
static void terminate_child(pid_t pid, int signal_number) {
    if (signal_number == SIGTERM) {
        kill(pid, SIGTERM);
        kill(pid, SIGCONT);
        uint64_t deadline = monotonic_ms() + 1000;
        while (monotonic_ms() < deadline) {
            pid_t result = waitpid(pid, NULL, WNOHANG);
            if (result == pid || (result < 0 && errno != EINTR)) return;
            usleep(10000);
        }
    }
    kill(pid, SIGKILL);
    while (waitpid(pid, NULL, 0)<0 && errno==EINTR) {}
}
static void stop_with_parent(pid_t parent) {
    if (prctl(PR_SET_PDEATHSIG,SIGKILL)<0 || getppid()!=parent) _exit(126);
}
static bool fitting_window, fit_error;
static int report_x_error(Display *display,XErrorEvent *error) {
    char message[256];
    XGetErrorText(display,error->error_code,message,sizeof message);
    fprintf(stderr,"X11 request %u: %s\n",error->request_code,message);
    if(fitting_window) fit_error=true;
    return 0;
}
static int report_x_io_error(Display *display) {
    (void)display;
    fprintf(stderr,"X11 display connection lost\n");
    _exit(125);
}

// GTK waits for the window manager to acknowledge its EWMH fullscreen request.
struct browser_wm { Atom state, fullscreen, change_state; };
static struct browser_wm start_browser_wm(Display *d, Window root) {
    Atom check=XInternAtom(d,"_NET_SUPPORTING_WM_CHECK",False);
    Window owner=XCreateSimpleWindow(d,root,0,0,1,1,0,0,0);
    XChangeProperty(d,root,check,XA_WINDOW,32,PropModeReplace,(unsigned char*)&owner,1);
    XChangeProperty(d,owner,check,XA_WINDOW,32,PropModeReplace,(unsigned char*)&owner,1);
    XChangeProperty(d,owner,XInternAtom(d,"_NET_WM_NAME",False),XInternAtom(d,"UTF8_STRING",False),
                    8,PropModeReplace,(const unsigned char*)"Diamond",sizeof "Diamond" - 1);
    struct browser_wm wm={.state=XInternAtom(d,"_NET_WM_STATE",False),
                          .fullscreen=XInternAtom(d,"_NET_WM_STATE_FULLSCREEN",False)};
    Atom supported[]={check,wm.state,wm.fullscreen};
    XChangeProperty(d,root,XInternAtom(d,"_NET_SUPPORTED",False),XA_ATOM,32,PropModeReplace,
                    (unsigned char*)supported,3);
    XSelectInput(d,root,SubstructureNotifyMask);
    XSync(d,False);
    return wm;
}
static bool display_events(Display *d, const struct browser_wm *wm, int damage_event, uint64_t *next_check) {
    bool changed = false;
    while (XPending(d)) {
        XEvent e;
        XNextEvent(d,&e);
        if (e.type == damage_event) changed = true;
        if (e.type == MapNotify || e.type == UnmapNotify || e.type == DestroyNotify || e.type == ReparentNotify)
            *next_check = 0;
        if (!wm || e.type!=ClientMessage || e.xclient.format!=32)
            continue;
        // GTK sends WM_CHANGE_STATE when Android moves its root task to the
        // background. Leave the window mapped for resume. The dashboard owns
        // the pause handshake, framebuffer and Recent Apps entry.
        if (wm->change_state && e.xclient.message_type == wm->change_state &&
            browser_window && e.xclient.window == browser_window && e.xclient.data.l[0] == IconicState) {
            (void)send(STDIN_FILENO, "B\n", 2, MSG_NOSIGNAL | MSG_DONTWAIT);
            continue;
        }
        if (e.xclient.message_type!=wm->state) continue;
        long *arg=e.xclient.data.l;
        if ((Atom)arg[1]!=wm->fullscreen && (Atom)arg[2]!=wm->fullscreen) continue;
        if (arg[0]<0 || arg[0]>2) continue;
        Window window=e.xclient.window;
        Atom type;
        int format;
        unsigned long n,left;
        unsigned char *bytes=NULL;
        if (XGetWindowProperty(d,window,wm->state,0,1024,False,XA_ATOM,&type,&format,&n,&left,&bytes)!=Success)
            continue;
        if (!left && (type==None || (type==XA_ATOM && format==32))) {
            Atom *states=(Atom*)bytes;
            unsigned long count=0;
            for (unsigned long i=0;i<n;++i) if(states[i]!=wm->fullscreen) states[count++]=states[i];
            bool active=count<n, want=arg[0]==1 || (arg[0]==2 && !active);
            if (want!=active) {
                if (want) XChangeProperty(d,window,wm->state,XA_ATOM,32,PropModeAppend,(const unsigned char*)&wm->fullscreen,1);
                else XChangeProperty(d,window,wm->state,XA_ATOM,32,PropModeReplace,bytes,(int)count);
                XMoveResizeWindow(d,window,0,0,browser_width,keyboard_open?keyboard_top:browser_height);
            }
        }
        if (bytes) XFree(bytes);
    }
    return changed;
}

// Wake on a completed X11 update instead of sampling the display every
// eight milliseconds. Xlib may already have read the event into its queue.
// Leave both queues for display_events and control_input. The timeout keeps
// evdev, child status and heartbeat processing live when the image is still.
static void wait_for_game_damage(Display *display, const struct InputDevice *inputs, unsigned count) {
    if (XPending(display)) return;
    struct pollfd fds[2 + 32] = {
        { .fd = ConnectionNumber(display), .events = POLLIN },
        { .fd = STDIN_FILENO, .events = POLLIN },
    };
    // Input should wake the runner even when an app has stopped drawing.
    if (count > 32) count = 32;
    for (unsigned i = 0; i < count; ++i)
        fds[i+2] = (struct pollfd){ .fd = inputs[i].fd, .events = POLLIN };
    if (poll(fds, count + 2, 8) < 0 && errno != EINTR)
        usleep(8000);
}

// These timestamps end at the framebuffer write. Compare them with the
// game's X11 interval reports to separate delivery gaps from render time.
struct frame_timing {
    uint64_t start, previous, longest, copy_max;
    unsigned intervals, over50, over100;
};

static uint64_t timestamp_us(const struct timespec *ts) {
    return (uint64_t)ts->tv_sec * 1000000 + ts->tv_nsec / 1000;
}

static void record_frame(struct frame_timing *t, uint64_t begin, uint64_t end) {
    if (!t->previous) {
        t->start = t->previous = end;
        return;
    }
    uint64_t gap = end - t->previous;
    t->previous = end;
    ++t->intervals;
    if (gap > t->longest) t->longest = gap;
    if (end - begin > t->copy_max) t->copy_max = end - begin;
    if (gap > 50000) ++t->over50;
    if (gap > 100000) ++t->over100;
    if (end - t->start < 8000000) return;
    fprintf(stderr, "Diamond framebuffer %u intervals/%llu ms max_us=%llu copy_max_us=%llu over50=%u over100=%u\n",
            t->intervals, (unsigned long long)((end - t->start) / 1000),
            (unsigned long long)t->longest, (unsigned long long)t->copy_max, t->over50, t->over100);
    *t = (struct frame_timing){.start = end, .previous = end};
}

// The X server is private to one launch. An extractor can destroy its main
// window and show only a small, transient progress dialog. Wine owns the
// geometry and focus, including any windows opened by a child executable.
static bool windows_surface(const XWindowAttributes *a, int width, int height) {
    return a->map_state == IsViewable && a->class == InputOutput &&
           a->width >= 24 && a->height >= 12 && a->x < width && a->y < height &&
           a->x + a->width > 0 && a->y + a->height > 0;
}

static bool windows_window_visible(Display *display, Window root) {
    Window parent, returned, *children = NULL;
    unsigned count = 0;
    bool visible = false;
    if (XQueryTree(display, root, &returned, &parent, &children, &count)) {
        while (count) {
            XWindowAttributes a;
            if (XGetWindowAttributes(display, children[--count], &a) &&
                windows_surface(&a, browser_width, browser_height)) {
                visible = true;
                break;
            }
        }
    }
    if (children) XFree(children);
    return visible;
}

// A successfully exiting bootstrapper may have transferred control to
// another process. Keep its display while a child is visible, with a short
// grace period for the final unmap/map race. Do not wait on Wine services.
static bool windows_session_finished(bool primary_running, bool visible,
                                     uint64_t now, uint64_t *empty_since) {
    if (primary_running || visible) {
        *empty_since = 0;
        return false;
    }
    if (!*empty_since) *empty_since = now;
    return now - *empty_since >= 3000;
}

static bool fit_browser_window(Display *display, Window root) {
    Window parent, root_return, *children = NULL, candidate = None;
    unsigned count = 0;
    unsigned long largest = 0;
    fitting_window = true;
    fit_error = false;
    if (browser_window) {
        XWindowAttributes a;
        if (!XGetWindowAttributes(display, browser_window, &a) ||
            a.map_state != IsViewable || fit_error) {
            browser_window = None;
            browser_focus = None;
        } else {
            unsigned height = keyboard_open ? keyboard_top : browser_height;
            if (a.x || a.y || a.border_width || (unsigned)a.width != browser_width || (unsigned)a.height != height) {
                if (a.border_width) XSetWindowBorderWidth(display,browser_window,0);
                XMoveResizeWindow(display,browser_window,0,0,browser_width,height);
            }
        }
    }
    if (XQueryTree(display, root, &root_return, &parent, &children, &count)) {
        for (unsigned i = 0; !browser_window && i < count; ++i) {
            XWindowAttributes a;
            Window transient;
            if (!XGetWindowAttributes(display, children[i], &a) ||
                a.map_state != IsViewable || a.override_redirect ||
                a.class != InputOutput || a.width <= 100 || a.height <= 100 ||
                XGetTransientForHint(display, children[i], &transient)) continue;
            unsigned long area = (unsigned long)a.width * a.height;
            if (area > largest) { largest = area; candidate = children[i]; }
        }
    }
    XSync(display, False);
    fit_error = false;
    if (candidate && diamond_client_geometry(display, candidate)) {
        // Leave positioning and subsequent focus changes to the guest.
        if (children) XFree(children);
        fitting_window = false;
        return true;
    }
    if (candidate) {
        XSetWindowBorderWidth(display,candidate,0);
        XMoveResizeWindow(display, candidate, 0, 0, browser_width,
                          keyboard_open ? keyboard_top : browser_height);
        XSync(display, False);
        if (!fit_error) browser_window = candidate;
    }
    // Xvfb has no window manager. Give the topmost mapped dialog keyboard
    // focus so browser prompts can accept input, then restore the main window.
    Window focus = browser_window;
    for (unsigned i = count; browser_window && children && i > 0; --i) {
        Window window = children[i - 1], owner;
        XWindowAttributes a;
        if (window != browser_window && XGetTransientForHint(display, window, &owner) &&
            XGetWindowAttributes(display, window, &a) && a.map_state == IsViewable &&
            !a.override_redirect && a.class == InputOutput) {
            focus = window;
            break;
        }
    }
    if (children) XFree(children);
    if (focus && focus != browser_focus) {
        XSync(display, False);
        fit_error = false;
        XSetInputFocus(display, focus, RevertToParent, CurrentTime);
        XSync(display, False);
        if (!fit_error) browser_focus = focus;
    }
    fitting_window = false;
    return browser_window != None;
}
/* SDL maps its player window after opening the input streams. Keep the
 * dashboard animation on screen while the X server still has only its root.
 */
static bool media_window_ready(Display *display, Window root) {
    Window returned, parent, *children = NULL;
    unsigned count = 0;
    bool ready = false;
    if (XQueryTree(display,root,&returned,&parent,&children,&count)) {
        for (unsigned i=0; i<count && !ready; ++i) {
            XWindowAttributes a;
            ready = XGetWindowAttributes(display,children[i],&a) &&
                    a.class == InputOutput && a.map_state == IsViewable && a.width>1 && a.height>1;
            if (ready) XSetInputFocus(display,children[i],RevertToParent,CurrentTime);
        }
    }
    if (children) XFree(children);
    return ready;
}

static void virtualgl_options(void) {
    setenv("VGL_COMPRESS","proxy",1);
    setenv("VGL_READBACK","sync",1);
    setenv("VGL_PROBEGLX","0",1);
    // Avoid picking up libraries shipped in a guest's own directory.
    setenv("VGL_EGLLIB","/lib/arm-linux-gnueabihf/libEGL.so.1",1);
    setenv("VGL_GLLIB","/lib/arm-linux-gnueabihf/libGL.so.1",1);
}

static bool probe_app_gl(const char *node) {
    int output[2], status;
    if (pipe2(output,O_CLOEXEC)<0) return false;
    pid_t parent=getpid(), child=fork();
    if (child==0) {
        stop_with_parent(parent);
        if (dup2(output[1],STDOUT_FILENO)<0) _exit(1);
        execl("/usr/bin/diamond-gl-device","diamond-gl-device",node,(char*)NULL);
        _exit(1);
    }
    close(output[1]);
    char which[32]={0};
    ssize_t n;
    do { n=read(output[0],which,sizeof which-1); } while (n<0 && errno==EINTR);
    close(output[0]);
    if (child<=0) return false;
    while (waitpid(child,&status,0)<0) if (errno!=EINTR) return false;
    if (!WIFEXITED(status) || WEXITSTATUS(status) || n<5 || strncmp(which,"egl",3) ||
        which[n-1]!='\n' || strspn(which+3,"0123456789")!=(size_t)n-4) return false;
    which[n-1]=0;
    setenv("VGL_DISPLAY",which,1);
    virtualgl_options();
    setenv("LD_PRELOAD","/lib/arm-linux-gnueabihf/libdlfaker.so:/lib/arm-linux-gnueabihf/libvglfaker.so",1);
    child=fork();
    if (child==0) {
        stop_with_parent(parent);
        execl("/usr/bin/diamond-gl-device","diamond-gl-device","--present",(char*)NULL);
        _exit(1);
    }
    if (child>0) {
        pid_t waited;
        do { waited=waitpid(child,&status,0); } while (waited<0 && errno==EINTR);
        if (waited==child && WIFEXITED(status) && !WEXITSTATUS(status)) return true;
    }
    unsetenv("LD_PRELOAD");
    return false;
}

// Keep the two driver probes off GTK's startup path. Only the selected Wine
// process needs their result and the VirtualGL interposer. Older apps images
// lack the catalog helper and still expect synchronous setup.
static bool start_windows_probe(void) {
    int result[2];
    if (access("/opt/diamond-apk/share/apk-starter/apk_starter/diamond_catalog.py",R_OK)
        || pipe2(result,O_CLOEXEC)) return false;
    pid_t parent=getpid(), child=fork();
    if (!child) {
        close(result[0]);
        stop_with_parent(parent);
        setenv("DIAMOND_LIMA_GLX","1",1);
        if (probe_app_gl(render_node)) {
            const char *display=getenv("VGL_DISPLAY");
            if (display && write(result[1],display,strlen(display))<0) _exit(1);
        }
        _exit(0);
    }
    close(result[1]);
    char fd[24];
    snprintf(fd,sizeof fd,"%d",result[0]);
    if (child<0 || fcntl(result[0],F_SETFD,0)<0 || setenv("DIAMOND_WINDOWS_GL_FD",fd,1)) {
        close(result[0]);
        return false;
    }
    virtualgl_options();
    return true;
}
static bool configure_app_gl(void) {
    if (access("/usr/bin/diamond-gl-device",X_OK)) return false;
    const char *vendor="/usr/share/glvnd/egl_vendor.d/50_diamond.json";
    if (!access(vendor,R_OK)) setenv("__EGL_VENDOR_LIBRARY_FILENAMES",vendor,1);
    if (*render_node) {
        unsetenv("LIBGL_ALWAYS_SOFTWARE");
        setenv("DIAMOND_LIMA_GLX","1",1);
        if (probe_app_gl(render_node)) return true;
        unsetenv("DIAMOND_LIMA_GLX");
        fprintf(stderr,"Mali X11 presentation unavailable; selecting software rendering\n");
    }
    setenv("LIBGL_ALWAYS_SOFTWARE","1",1);
    (void)probe_app_gl("");
    return false;
}
static bool configure_android_gl(void) {
    setenv("DIAMOND_HANDHELD_POINTER","1",1);
    // Keep the lightweight collection renderer out of guest processes.
    unsetenv("SDL_RENDER_DRIVER");
    unsetenv("LIBGL_ALWAYS_SOFTWARE");
    setenv("DIAMOND_REQUIRE_GPU","1",1);
    setenv("DIAMOND_LIMA_GLX","1",1);
    setenv("GDK_DISABLE","vulkan,egl",1);
    const char *vendor="/usr/share/glvnd/egl_vendor.d/50_diamond.json";
    if (!access(vendor,R_OK)) setenv("__EGL_VENDOR_LIBRARY_FILENAMES",vendor,1);
    setenv("GTK_A11Y","none",1);
    if (*render_node && probe_app_gl(render_node)) return true;
    fprintf(stderr,"Android requires a working Mali X11 presentation path. Check the GPU driver.\n");
    return false;
}
static int prepare_browser(void) {
    const char *home="/tmp/home";
    setenv("LD_LIBRARY_PATH","/opt/firefox:/lib/arm-linux-gnueabihf",1);
    setenv("GDK_BACKEND","x11",1);
    setenv("GSETTINGS_BACKEND","memory",1);
    // The private X11 session has no desktop bus. Avoid X11 dbus autolaunch
    // and its retries on media that does not contain a desktop session.
    setenv("DBUS_SESSION_BUS_ADDRESS","unix:path=/tmp/runtime/bus",1);
    setenv("PATH","/opt/firefox:/usr/bin:/bin",1);
    setenv("XDG_CONFIG_HOME",home,1);
    setenv("XDG_CACHE_HOME","/tmp/home/cache",1);
    setenv("XDG_DATA_HOME",home,1);
    setenv("USER","diamond",1); setenv("LOGNAME","diamond",1);
    if (copy_file("diamond-profile/user.js", "/tmp/home/profile/user.js")<0 ||
        (access("/tmp/home/profile/bookmarks.html",F_OK)<0 && copy_file("diamond-profile/bookmarks.html", "/tmp/home/profile/bookmarks.html")<0)) return -1;
    // Firefox selects its compositor in its GPU process. VirtualGL interposition
    // also wraps its content, decoder and sandbox helper processes.
    if (*render_node) unsetenv("LIBGL_ALWAYS_SOFTWARE");
    setenv("NO_AT_BRIDGE","1",1);
    return 0;
}

static unsigned long startup_resident_pages(pid_t app) {
    char path[48];
    unsigned long pages = 0;
    snprintf(path, sizeof path, "/proc/%ld/statm", (long)app);
    FILE *statm = fopen(path, "r");
    if (statm) {
        if (fscanf(statm, "%*s %lu", &pages) != 1) pages = 0;
        fclose(statm);
    }
    return pages;
}
static int debug_open_package(const char *base, const char *id)
{
    int root = open(base, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (root < 0) return -1;
    int package = openat(root, id, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
    int error = errno;
    close(root);
    if (package < 0) { errno = error; return -1; }
    if (flock(package, LOCK_SH | LOCK_NB)) { error = errno; close(package); errno = error; return -1; }
    return package;
}

// Both launch paths pin the package root inside the guest. Check the export
// marker there before a library game changes to the executable's directory.
static bool native_gles_package(int package)
{
    int marker = package_file(package, "axslc/diamond-gles2");
    if (marker < 0) return false;
    struct stat info;
    char version[3];
    bool valid = !fstat(marker, &info) && S_ISREG(info.st_mode) && info.st_size == 2 &&
        read(marker, version, sizeof version) == 2 && !memcmp(version, "1\n", 2);
    close(marker);
    return valid;
}

int main(int argc,char **argv) {
    const uint64_t started_at=monotonic_ms();
    if (argc==2 && !strcmp(argv[1],"--warm-launchers")) {
        // Only hint the shared, read-only image. No profile mounts, input
        // devices, child apps or persistent allocations on the Home screen.
        diamond_prefetch_display(ROOT,1,1);
        return 0;
    }
    if (argc == 2 && (!strcmp(argv[1],"--warm-firefox") || !strcmp(argv[1],"browser"))) return 2;
    bool xbox=argc==2 && !strcmp(argv[1],"xbox");
    const bool browser=false;
    bool android=argc==2 && !strcmp(argv[1],"android");
    bool virtua=argc==2 && !strcmp(argv[1],"virtua");
    bool box86=argc==2 && !strcmp(argv[1],"box86");
    bool camera=argc==2 && !strcmp(argv[1],"camera");
    if (argc == 2 && !strcmp(argv[1], "neogeo-library")) return neogeo_library(ROOT);
    bool neogeo = (argc == 2 || (argc == 3 && neogeo_slug(argv[2]))) && !strcmp(argv[1], "neogeo");
    books = argc == 2 && !strcmp(argv[1], "books");
    dashboard_controls = camera || neogeo || books;
    bool compat=android||box86||virtua;
    const char *guest=compat ? getenv("DIAMOND_LAUNCH_ENTRY") : NULL;
    if (guest && (!*guest || strlen(guest)>=PATH_MAX || strpbrk(guest,"\r\n") ||
        (android && (guest[0]=='-' || strchr(guest,'/'))))) return 2;
    unified=virtua && !guest && !access(ROOT DIAMOND_COLLECTION_MODULE,R_OK);
    bool debug_app = argc >= 3 && argc <= 35 && !strcmp(argv[1], "debug-app") && app_name(argv[2]);
    bool library_game = argc==4 && !strcmp(argv[1],"library-game");
    if ((compat || camera || neogeo || debug_app || library_game) &&
        !access("/usb/diamond-apps.marker", F_OK) &&
        (access("/run/diamond-sd-ready", F_OK) || !access("/storage-cancel", F_OK) ||
         !access("/run/diamond-sd-initialize", F_OK) || !access("/run/diamond-sd-erase-percent", F_OK))) {
        fprintf(stderr, "SD card not ready\n");
        return 1;
    }
    int library_fd = -1;
    if (library_game) {
        char *end;
        long n=strtol(argv[3],&end,10);
        struct stat st;
        if (*end || n<3 || n>INT_MAX || fstat(n,&st)<0 || !S_ISDIR(st.st_mode)) return 2;
        library_fd=(int)n;
        debug_app=true;
    }
    char executable[1024] = {0}, guest_source[PATH_MAX];
    int package = -1, program = -1;
    bool debug_apk = false, apk_install_only = false, debug_windows = false;
    if (debug_app && !library_game) {
        package = debug_open_package(DEBUG_APPS, argv[2]);
        if (package < 0) { perror("Open deployed application"); return 1; }
        enum debug_app_kind kind = debug_package_kind(package);
        program = installed_executable(package, executable, sizeof executable);
        if (kind == DEBUG_APP_INVALID || program < 0) {
            fprintf(stderr, "Deployed application metadata or entry is invalid.\n"); return 1;
        }
        debug_apk = kind == DEBUG_APP_APK;
        debug_windows = kind == DEBUG_APP_WINDOWS;
        if (!debug_apk && !debug_windows && kind != DEBUG_APP_LINUX) {
            fprintf(stderr, "Deployed guest kind is not available in this runtime.\n"); return 1;
        }
        if (debug_windows) {
            int tile=windows_lease_for_id(argv[2],package);
            if (tile<0) { perror("Windows deployment"); return 1; }
            close(package);
            package=tile;
        }
        if ((debug_apk || debug_windows) &&
            diamond_debug_guest_source(debug_apk ? program : package, guest_source)) {
            perror("Locate deployed guest package"); return 1;
        }
        if (debug_apk) {
            /* The authenticated launcher may pass its existing --debug
             * tag and the single reserved install action. Nothing is
             * forwarded as an Android argument or interpreted as a path. */
            int first = argc > 3 && !strcmp(argv[3], "--debug") ? 4 : 3;
            apk_install_only = argc == first + 1 && !strcmp(argv[first], DIAMOND_DEBUG_APK_INSTALL_ONLY);
            if (argc != first && !apk_install_only) {
                fprintf(stderr, "Deployed APKs do not take guest arguments.\n"); return 2;
            }
            if (diamond_debug_apk_check(program, executable)) { perror("Invalid deployed APK"); return 1; }
            if (diamond_debug_apk_available(ROOT)) {
                fprintf(stderr, "Android runtime is unavailable; install the matching Diamond apps image.\n"); return 1;
            }
            android = compat = true;
        } else if (argc == 4 && !strcmp(argv[3], DIAMOND_DEBUG_APK_INSTALL_ONLY)) {
            fprintf(stderr, "Install-only requires a deployed APK.\n"); return 2;
        }
    }
    int media_fd = -1;
    const char *stream=NULL;
    char snapshot[PATH_MAX] = "";
    if (!browser && !xbox && !compat && !debug_app && !camera && !neogeo && !books) {
        if ((argc != 3 && argc != 4) || strcmp(argv[1],"media") ||
            (strncmp(argv[2],"/share/media/",13) && strncmp(argv[2],"/share/downloads/",17) &&
             (argc != 4 || strncmp(argv[2],"/storage/",9)))) return 2;
        if (argc == 4) {
            unsigned port; int at=0;
            if (sscanf(argv[3],"http://127.0.0.1:%u/%n",&port,&at)==1 && port && port<=65535 && at &&
                strlen(argv[3]+at)==32 && strspn(argv[3]+at,"0123456789abcdef")==32) stream=argv[3];
        }
        if (argc == 4 && !stream) {
            char *end;
            long number = strtol(argv[3],&end,10);
            struct stat st;
            const char *name = strrchr(argv[2],'/') + 1;
            if (*end || number < 3 || number > INT_MAX || fstat(number,&st) || !S_ISREG(st.st_mode) ||
                !*name || !strcmp(name,".") || !strcmp(name,"..") ||
                snprintf(snapshot,sizeof snapshot,"/tmp/media/%s",name) >= (int)sizeof snapshot) return 2;
            char source[64];
            snprintf(source,sizeof source,"/proc/self/fd/%ld",number);
            media_fd = open(source,O_RDONLY|O_CLOEXEC);
            close((int)number);
            if (media_fd < 0) { perror("Open media snapshot"); return 1; }
        }
    }
    if (apk_install_only) {
        /* Install has no window. Do not create Xvfb, a framebuffer owner,
         * input devices, or a session bus just to stage the signed APK. */
        pid_t dashboard = getppid();
        if (enter_runtime(false, false, true, false, false, false, false, false, -1, -1, &media_fd, NULL, NULL, false, program, guest_source)) {
            perror("Android SD install environment"); return 1;
        }
        close(program); close(package);
        char active[32];
        int length = snprintf(active, sizeof active, "I%ld\n", (long)getpid());
        (void)send(STDIN_FILENO, active, length, MSG_NOSIGNAL | MSG_DONTWAIT);
        if (fcntl(STDIN_FILENO, F_SETFD, FD_CLOEXEC) || setgroups(0, NULL) ||
            setgid(65534) || setuid(65534) || prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)) {
            perror("Android install credentials"); return 126;
        }
        stop_with_parent(dashboard);
        diamond_debug_apk_exec(true, false);
        perror("Android APK installer"); return 127;
    }
    /* Prefer retiring this foreground workload under memory pressure. */
    int adj = open("/proc/self/oom_score_adj", O_WRONLY|O_CLOEXEC);
    if (adj >= 0) { if (write(adj,"400",3) < 0) perror("oom_score_adj"); close(adj); }
    int fb=open("/dev/fb0",O_RDWR|O_CLOEXEC);
    struct fb_var_screeninfo var;
    struct fb_fix_screeninfo fix;
    if(fb<0 || ioctl(fb,FBIOGET_VSCREENINFO,&var)<0 || ioctl(fb,FBIOGET_FSCREENINFO,&fix)<0) { perror("Application framebuffer"); return 1; }
    if(!var.xres || !var.yres || var.xres>4096 || var.yres>4096 || fix.line_length/4<var.xres || var.bits_per_pixel!=32) { fprintf(stderr,"Unsupported framebuffer depth: %u\n",var.bits_per_pixel); return 1; }
    browser_width = var.xres;
    browser_height = var.yres;
    if((mkdir("/run",0755)<0&&errno!=EEXIST)||(mkdir("/run/j36",0755)<0&&errno!=EEXIST)){perror("Notification runtime directory");return 1;}
    char notification_path[96];
    snprintf(notification_path,sizeof notification_path,"/run/j36/notifications-%ld",(long)getpid());
    notification_fd=open(notification_path,O_RDWR|O_CREAT|O_EXCL|O_CLOEXEC|O_NOFOLLOW,0600);
    if(notification_fd<0){perror("Notification overlay");return 1;}
    host_devices=open("/dev",O_RDONLY|O_DIRECTORY|O_CLOEXEC);
    bool gamepad_only=(debug_app && !debug_apk && !debug_windows) || xbox;
    if (gamepad_only || (compat && !unified)) {
        int check=host_devices<0?-1:openat(host_devices,"uinput",O_RDWR|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
        if(check>=0) {
            close(check);
            virtual_devices=open("/sys/devices/virtual",O_RDONLY|O_DIRECTORY|O_CLOEXEC);
        }
        if(virtual_devices<0 && gamepad_only){
            fprintf(stderr,"Managed game controllers require uinput and sysfs in the matching Diamond kernel.\n");
            return 1;
        }
    }
    char notification_ready[48];int ready_length=snprintf(notification_ready,sizeof notification_ready,"N%ld\n",(long)getpid());
    (void)send(STDIN_FILENO,notification_ready,(size_t)ready_length,MSG_NOSIGNAL);
    ime.android = android || debug_apk || unified;
    ime.windows = (box86 && guest) || debug_windows;
    if (browser || ime.android || ime.windows) {
        if ((mkdir("/run",0755)<0 && errno!=EEXIST) ||
            (mkdir("/run/j36",0755)<0 && errno!=EEXIST)) {
            perror("Browser runtime directory"); return 1;
        }
        keyboard_fd = open("/run/j36/browser-keyboard",O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
        if (keyboard_fd < 0) { perror("Browser keyboard overlay"); return 1; }
    }
    struct InputDevice inputs[32];
    int input_directory = open("/dev/input", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    int input_watch = input_directory >= 0 ? watch_inputs("/dev/input") : -1;
    int resolver_directory = (browser || xbox || compat) ? open("/etc",O_RDONLY|O_DIRECTORY|O_CLOEXEC) : -1;
    int windows_apps = (box86 || unified) && !debug_app && !guest ? view_directory(AT_FDCWD,DEBUG_APPS) : -1;
    fcntl(STDIN_FILENO,F_SETFL,O_NONBLOCK);
    fcntl(STDIN_FILENO,F_SETFD,FD_CLOEXEC);
    diamond_prefetch_display(ROOT, android || box86 || virtua || camera || books, android || (box86 && !guest) || virtua);
    if ((android && guest) || debug_apk) {
        prefetch_startup(ROOT "/opt/diamond-apk/lib/art/libart.so", 4 << 20);
        prefetch_startup(ROOT "/opt/diamond-apk/lib/java/dex/android_translation_layer/api-impl.jar", 2 << 20);
    }
    if (browser || xbox) {
        prefetch_startup(browser ? ROOT "/opt/firefox/libxul.so" : ROOT "/usr/bin/openxcloud", 4 << 20);
    }
    if(enter_runtime(browser, xbox, android, box86, virtua, camera, neogeo, debug_app && !debug_apk, library_fd, debug_windows ? package : -1, &media_fd, snapshot, argc > 2 ? argv[2] : NULL, stream!=NULL, debug_apk ? program : -1, debug_apk || debug_windows ? guest_source : NULL)<0) { perror("Diamond app environment"); return 1; }
    if (*snapshot) argv[2] = snapshot;
    int gamepads = -1;
    if (virtual_devices>=0) {
        gamepads = open("/dev/input", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
        if (gamepads < 0) { perror("Game controller directory"); return 1; }
    }
    bool retry_inputs;
    unsigned count = refresh_inputs(input_directory, gamepads, inputs, 0, &retry_inputs);
    if (debug_apk) { close(program); close(package); program = package = -1; }
    if (debug_app && !debug_apk && !library_game) {
        /* Never fchdir to an open directory from outside the guest mount.
         * Reopen on the guest side and confirm the pinned inode identity. */
        int local = debug_windows ? open("/tmp/game", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
                                  : debug_open_package("/opt/diamond-debug", argv[2]);
        struct stat before, after;
        if (local < 0 || fstat(package, &before) || fstat(local, &after) ||
            before.st_dev != after.st_dev || before.st_ino != after.st_ino) {
            fprintf(stderr,"Deployed package changed while opening the guest environment.\n"); return 1;
        }
        if (!debug_windows) {
            /* The original fd pins the card's noexec mount. Use the runtime's
             * read-only app mount for fexecve, retaining the same entry inode. */
            int entry = *executable ? package_file(local, executable) : fcntl(local, F_DUPFD_CLOEXEC, 3);
            if (entry < 0) { perror("Open deployed executable in runtime"); return 1; }
            if (fstat(program, &before) || fstat(entry, &after) ||
                before.st_dev != after.st_dev || before.st_ino != after.st_ino) {
                fprintf(stderr,"Deployed executable changed while opening the guest environment.\n"); return 1;
            }
            close(program);
            program = entry;
        }
        /* Acquire the in-guest lease before dropping the original one. */
        if (debug_windows && (flock(local, LOCK_SH | LOCK_NB) ||
            diamond_debug_windows_preflight(program))) return 1;
        close(package); package = local;
    }
    if (library_game) {
        package=open("/tmp/game",O_RDONLY|O_DIRECTORY|O_CLOEXEC);
        program=package_file(package,argv[2]);
        if (program<0 || strlen(argv[2])>=sizeof executable) { perror("Open library game"); return 1; }
        strcpy(executable,argv[2]);
    }
    char resolution[64], display_name[32];
    snprintf(resolution,sizeof resolution,"%ux%ux24",var.xres,var.yres);
    if (android) {
        char width[16], height[16];
        snprintf(width, sizeof width, "%u", var.xres);
        snprintf(height, sizeof height, "%u", var.yres);
        if (setenv("DIAMOND_APP_WIDTH", width, 1) || setenv("DIAMOND_APP_HEIGHT", height, 1)) return 1;
    }
    // The X11 abstract socket namespace is shared across mount namespaces.
    // Give each runner its own display so a stale server cannot be reused.
    pid_t runner=getpid();
    snprintf(display_name,sizeof display_name,":%ld",1000L+(long)runner%50000L);
    if(setenv("DISPLAY",display_name,1)<0) return 1;
    if (mkdir("/tmp/scanout",0700)<0) { perror("Media scanout"); return 1; }
    const uint64_t display_at=monotonic_ms();
    pid_t server=fork();
    if(server==0) { stop_with_parent(runner);
        const char *ext = argc > 2 ? strrchr(argv[2],'.') : NULL;
        // The compatibility launchers share their server with 3D guests.
        bool glx = !unified && (compat || xbox || debug_app ||
            (!camera && !books && *render_node && (browser || !ext || strcasecmp(ext,".mp3"))));
        // The shared XWD otherwise contains a persistent server-side cursor,
        // even in gamepad-only apps. Composite one arrow on active input.
        execl("/usr/bin/Xvfb","Xvfb",display_name,"-screen","0",resolution,"-fbdir","/tmp/scanout","-nocursor","-nolisten","tcp","-ac","-noreset",glx ? "+extension" : "-extension","GLX",(char*)NULL);
        perror("Xvfb launch"); _exit(127);
    }
    if(server<0) { perror("Xvfb fork"); return 1; }
    Display *display=NULL;
    bool paused=false, has_frame=false, presented=false;
    uint64_t last_heartbeat = 0;
    for(int i=0;i<1000 && !display;) {
        enum control_status control = control_input(NULL,0,inputs,count,&paused,fb,has_frame);
        if (control != CONTROL_READY) {
            terminate_child(server,SIGTERM);
            return control == CONTROL_CLOSED ? 0 : 1;
        }
        if (paused) { usleep(16000); continue; }
        i++;
        if(terminated(server)) { fprintf(stderr,"Xvfb exited during initialization\n"); return 1; }
        // XOpenDisplay can block on the server's still-initializing socket.
        // Wait for the socket to appear without a fixed delay per attempt.
        if (access("/tmp/.X11-unix",F_OK)==0) display=XOpenDisplay(display_name);
        if (!display) usleep(10000);
    }
    if(!display) { fprintf(stderr,"Xvfb display connection timed out\n"); terminate_child(server,SIGTERM); return 1; }
    XSetErrorHandler(report_x_error);
    XSetIOErrorHandler(report_x_io_error);
    Window root=DefaultRootWindow(display);
    struct browser_wm wm={0};
    const bool windows_session = (box86 && guest) || debug_windows;
    if (browser || xbox || compat || debug_windows || camera || neogeo || books) wm=start_browser_wm(display,root);
    if (android && (guest || debug_apk)) wm.change_state=XInternAtom(display,"WM_CHANGE_STATE",False);
    int event_base, damage_error;
    Damage damage = None;
    if (XDamageQueryExtension(display,&event_base,&damage_error)) {
        int major, minor;
        if (XDamageQueryVersion(display,&major,&minor))
            damage=XDamageCreate(display,root,XDamageReportNonEmpty);
    }
    bool redraw=true, last_overlay=false;
    int last_x=-1, last_y=-1;
    struct scanout scan = {0};
    XImage *overlay = NULL;
    if (open_scanout(&scan,var.xres,var.yres)) {
        overlay = XCreateImage(display,DefaultVisual(display,DefaultScreen(display)),24,ZPixmap,0,NULL,
                               var.xres,var.yres,32,0);
        if (overlay && !(overlay->data=malloc((size_t)overlay->bytes_per_line * var.yres))) {
            XDestroyImage(overlay);
            overlay=NULL;
        }
    }
    if (!browser && !xbox && !compat && !debug_app && !camera && !neogeo && !books) {
        const char *extension = strrchr(argv[2],'.');
        music_controls = extension && !strcasecmp(extension,".mp3") && !access("/tmp/diamond-music",X_OK);
        controls_until = monotonic_ms() + 4000;
    }
    fprintf(stderr,"X11 display ready (%ux%u)\n",var.xres,var.yres);
    int video_fd=-1;
    unsigned video_front=0;
    bool video_active=false;
    struct video_scanout *video=MAP_FAILED;
    size_t video_bytes=(size_t)var.xres*var.yres*4;
    if (!browser && !xbox && !compat && !debug_app && !camera && !neogeo && !books && !music_controls && overlay && overlay->bytes_per_line==(int)var.xres*4) {
        video_fd=memfd_create("diamond-video-scanout",MFD_CLOEXEC|MFD_ALLOW_SEALING);
        size_t bytes=video_mapping_size(var.xres,var.yres);
        if (video_fd>=0 && !ftruncate(video_fd,(off_t)bytes) &&
            !fcntl(video_fd,F_ADD_SEALS,F_SEAL_SHRINK|F_SEAL_GROW|F_SEAL_SEAL)) {
            video=mmap(NULL,bytes,PROT_READ|PROT_WRITE,MAP_SHARED,video_fd,0);
            if (video!=MAP_FAILED) atomic_init(&video->middle,1);
        }
    }
    bool measure_frames = false;
    struct frame_timing timing = {0};
    if (debug_app && !debug_apk && !debug_windows && !library_game && *executable) {
        int marker = package_file(package,"axslc/diamond-gles2-stats");
        if (marker >= 0) {
            struct stat info;
            measure_frames = !fstat(marker, &info) && S_ISREG(info.st_mode);
            close(marker);
        }
    }
    const bool launcher = compat && !debug_app && !guest;
    const bool task_launcher = launcher && (unified || android || box86);
    int input_control[2] = {-1, -1};
    if (launcher && pipe2(input_control, O_NONBLOCK | O_CLOEXEC) < 0) {
        perror("Launcher input control");
        terminate_child(server, SIGTERM);
        return 1;
    }
    int buttons[2]={-1,-1};
    if (launcher && socketpair(AF_UNIX,SOCK_DGRAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0,buttons)<0)
        perror("Launcher buttons");
    const uint64_t app_at=monotonic_ms();
    bool reported=false;
    pid_t app=fork();
    if(app==0) {
        stop_with_parent(runner);
        // Applications receive the shared filesystem and private temporary storage.
        // They run without root privileges inside the isolated runtime.
        close(ConnectionNumber(display));
        if (keyboard_fd >= 0) close(keyboard_fd);
        if(notification_fd>=0)close(notification_fd);
        if(host_devices>=0)close(host_devices);
        if(virtual_devices>=0)close(virtual_devices);
        if (input_watch >= 0) close(input_watch);
        for(unsigned i=0;i<count;i++)if(inputs[i].proxy.fd>=0)close(inputs[i].proxy.fd);
        if (input_directory >= 0) close(input_directory);
        if (windows_apps>=0) close(windows_apps);
        for (unsigned i = 0; i < count; i++) close(inputs[i].fd);
        if(setgroups(0,NULL)<0 || setgid(65534)<0 || setuid(65534)<0) { perror("Application credentials"); _exit(126); }
        if (launcher) {
            char fd[24];
            close(input_control[0]);
            snprintf(fd, sizeof fd, "%d", input_control[1]);
            // Older Virtua images already speak this protocol.
            const char *channel = virtua && !unified ? "DIAMOND_VIRTUA_CONTROL_FD" : "DIAMOND_LAUNCHER_CONTROL_FD";
            if (fcntl(input_control[1], F_SETFD, 0) < 0 || setenv(channel, fd, 1) < 0) _exit(126);
        }
        if (task_launcher && (buttons[1] < 0 || setenv("DIAMOND_TASKS","1",1) ||
                              setenv("DIAMOND_LAUNCH_LABELS","1",1))) _exit(126);
        if (buttons[1]>=0) {
            char fd[24];
            close(buttons[0]);
            if (windows_apps>=0 && setenv("DIAMOND_WINDOWS_MANAGEMENT","1",1)<0) _exit(126);
            snprintf(fd,sizeof fd,"%d",buttons[1]);
            if (fcntl(buttons[1],F_SETFD,0)<0 || setenv("DIAMOND_LAUNCHER_BUTTON_FD",fd,1)<0) _exit(126);
        }
        // Linux clears the parent-death signal when credentials change.
        stop_with_parent(runner);
        if (debug_apk) {
            if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)) { perror("Android launch restrictions"); _exit(126); }
            if (!configure_android_gl()) _exit(126);
            diamond_debug_apk_exec(false, true);
        } else if (debug_windows) {
            if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) || fchdir(package) ||
                setenv("DIAMOND_DEBUG_APP_ID", argv[2], 1) || setenv("DIAMOND_EXCHANGE", "/tmp/bridge-files", 1)) {
                perror("Windows application environment"); _exit(126);
            }
            char *leaf = strrchr(executable, '/');
            if (leaf) {
                *leaf++ = 0;
                if (chdir(executable)) { perror("Windows application directory"); _exit(126); }
            } else leaf = executable;
            (void)configure_app_gl();
            diamond_debug_windows_exec(program, leaf, argv+3);
        } else if (debug_app) {
            if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) < 0 || (*executable && fchdir(package))) {
                perror("Debug application environment"); _exit(126);
            }
            if (setenv("DIAMOND_DEBUG_APP_ID",argv[2],1) || setenv("DIAMOND_EXCHANGE","/tmp/bridge-files",1) ||
                // Compatibility with previously packaged LinuxArm PowerGame templates.
                setenv("MIXOS_DEBUG_APP_ID",argv[2],1) || setenv("MIXOS_EXCHANGE","/tmp/bridge-files",1) ||
                (*executable && setenv("LD_LIBRARY_PATH","$ORIGIN:$ORIGIN/lib:./lib:/lib/arm-linux-gnueabihf",1))) {
                perror("Debug application environment"); _exit(126);
            }
            // GLES2 exports open the Lima render node themselves. Xvfb still
            // handles input and presentation, with no VirtualGL interposer.
            if (*executable && native_gles_package(package)) {
                if (!*render_node) {
                    fprintf(stderr,"Native GLES2 requires the Mali render node.\n");
                    _exit(1);
                }
                unsetenv("LIBGL_ALWAYS_SOFTWARE");
                if (setenv("DIAMOND_RENDER_NODE",render_node,1)) {
                    perror("GLES2 render node"); _exit(126);
                }
            } else {
                (void)configure_app_gl();
            }
            if (library_game) {
                char *leaf=strrchr(executable,'/');
                if (leaf) {
                    *leaf=0;
                    if (chdir(executable)<0) { perror("Game directory"); _exit(126); }
                    argv[2]=leaf+1;
                } else argv[2]=executable;
                argv[3]=NULL;
            } else if (*executable) argv[2]=executable;
            fexecve(program,argv+2,environ);
        } else if (xbox) {
            unsetenv("OPENXCLOUD_DIAMOND_CREDENTIALS");
            unsetenv("OPENXCLOUD_MEMORY_TOKENS");
            if (xbox_credentials) setenv("OPENXCLOUD_DIAMOND_CREDENTIALS","/tmp/xbox-credentials",1);
            else setenv("OPENXCLOUD_MEMORY_TOKENS","1",1);
            setenv("XDG_CONFIG_HOME","/tmp/home/config",1);
            setenv("XDG_DATA_HOME","/tmp/home/data",1);
            /* The client lays out its desktop UI at a minimum of 900x560. */
            setenv("WINIT_X11_SCALE_FACTOR","0.70",1);
            if (*render_node) (void)configure_app_gl();
            execl("/usr/bin/openxcloud","openxcloud","--present","fifo",(char*)NULL);
        } else if(books) {
            if (prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0)) _exit(126);
            setenv("LANG","C.UTF-8",1);
            execl("/usr/bin/python3","python3","-B","/opt/diamond/books/reader.py",(char*)NULL);
        } else if(neogeo) {
            if (prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0)) _exit(126);
            if (*render_node) (void)configure_app_gl();
            if (argc == 3) execl("/usr/bin/neogeo","neogeo","--play",argv[2],(char*)NULL);
            else execl("/usr/bin/neogeo","neogeo",(char*)NULL);
        } else if(camera) {
            if (prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0)) _exit(126);
            setenv("LANG","C.UTF-8",1);setenv("LC_ALL","C.UTF-8",1);
            execl("/usr/bin/python3","python3","/opt/diamond/bin/diamond-camera.py",(char*)NULL);
        } else if(box86 || (virtua && !unified)) {
            if(prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0)<0) _exit(126);
            if (box86 && guest) {
                unsetenv("SDL_RENDER_DRIVER");
                unsetenv("LIBGL_ALWAYS_SOFTWARE");
                setenv("DIAMOND_REQUIRE_GPU","1",1);
                const char *vendor="/usr/share/glvnd/egl_vendor.d/50_diamond.json";
                if (!access(vendor,R_OK)) setenv("__EGL_VENDOR_LIBRARY_FILENAMES",vendor,1);
                // Probe in parallel with Python and private profile setup.
                // Keep synchronous GPU validation for older apps images.
                if (*render_node && start_windows_probe()) {
                    unsetenv("DIAMOND_WINDOWS_EGL");
                } else if (*render_node && configure_app_gl()) {
                    setenv("DIAMOND_WINDOWS_EGL","1",1);
                } else {
                    fprintf(stderr,"Windows requires GPU presentation on the J36. Check the Mali driver.\n");
                    _exit(126);
                }
            } else if (guest && *render_node) {
                unsetenv("SDL_RENDER_DRIVER");
                (void)configure_app_gl();
            } else if (box86 && *render_node) {
                unsetenv("LIBGL_ALWAYS_SOFTWARE");
                setenv("DIAMOND_REQUIRE_GPU","1",1);
                if (!start_windows_probe()) {
                    setenv("DIAMOND_LIMA_GLX","1",1);
                    if (probe_app_gl(render_node)) setenv("DIAMOND_WINDOWS_EGL","1",1);
                    else unsetenv("DIAMOND_LIMA_GLX");
                }
            }
            setenv("LANG","C.UTF-8",1);setenv("LC_ALL","C.UTF-8",1);
            execl("/usr/bin/dbus-run-session","dbus-run-session","--",
                  virtua ? "/opt/diamond-apk/bin/diamond-virtua" : "/opt/diamond-apk/bin/diamond-box86",(char*)NULL);
        } else if(android || unified) {
            if(prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0)<0 || setenv("DIAMOND_APK_ENVIRONMENT","1",1)) _exit(126);
            setenv("LANG","C.UTF-8",1);setenv("LC_ALL","C.UTF-8",1);
            if (unified) {
                if (setenv("DIAMOND_UNIFIED_LAUNCHER","1",1)) _exit(126);
            } else if (guest) {
                unsetenv("DIAMOND_LAUNCH_ENTRY");
                setenv("APK_STARTER_FROM_WINDOW","1",1);
                if (!configure_android_gl()) _exit(126);
            }
            execl("/usr/bin/dbus-run-session","dbus-run-session","--","/opt/diamond-apk/bin/apk-starter",guest,(char*)NULL);
        } else if(browser) {
            if(prepare_browser()<0) { perror("Browser environment/profile"); _exit(126); }
            char width[16], height[16];
            snprintf(width,sizeof width,"%u",browser_width);
            snprintf(height,sizeof height,"%u",browser_height);
            execl("/opt/firefox/firefox-esr","firefox-esr","--no-remote","--profile","/tmp/home/profile",
                  "--width",width,"--height",height,"about:blank",(char*)NULL);
        } else {
            if (media_fd >= 0 && fcntl(media_fd,F_SETFD,0)<0) { perror("Pass media snapshot"); _exit(126); }
            const char *ext=strrchr(argv[2],'.');
            const char *source=stream ? stream : argv[2];
            bool image=ext && (!strcasecmp(ext,".jpg") || !strcasecmp(ext,".jpeg") || !strcasecmp(ext,".png") || !strcasecmp(ext,".bmp") || !strcasecmp(ext,".webp"));
            if(image) execl("/usr/bin/ffplay","ffplay","-fs","-loglevel","error","-loop","0",source,(char*)NULL);
            else {
                char width[16], height[16];
                snprintf(width,sizeof width,"%u",var.xres);
                snprintf(height,sizeof height,"%u",var.yres);
                if (music_controls)
                    execl("/tmp/diamond-music","diamond-music",source,width,height,argv[2],(char*)NULL);
                if (video!=MAP_FAILED && fcntl(video_fd,F_SETFD,0)==0) {
                    char fd_text[32];
                    snprintf(fd_text,sizeof fd_text,"%d",video_fd);
                    setenv("DIAMOND_VIDEO_SCANOUT_FD",fd_text,1);
                } else if (*render_node && configure_app_gl()) {
                    setenv("DIAMOND_MEDIA_GL","1",1);
                    setenv("SDL_RENDER_DRIVER","opengl",1);
                }
                execl("/usr/bin/diamond-video","diamond-video",source,width,height,(char*)NULL);
                // Earlier cards have ffplay but no preparation helper.
                if (errno==ENOENT) execl("/usr/bin/ffplay","ffplay","-noborder","-x",width,"-y",height,
                    "-sync","audio","-framedrop","-af","aresample=48000","-autoexit",source,(char*)NULL);
            }
        }
        perror("Diamond launch"); _exit(127);
    }
    if (launcher) close(input_control[1]);
    if (buttons[1]>=0) close(buttons[1]);
    launcher_buttons=buttons[0];
    if (debug_app && app>0) {
        char message[32];
        int length=snprintf(message,sizeof message,"I%ld\n",(long)app);
        send(STDIN_FILENO,message,length,MSG_NOSIGNAL);
    }
    // Android and Windows opt in with S before mapping the grid. This keeps
    // pointer control working for guests on older apps images during OTA.
    bool selecting = virtua && launcher, last_cursor = false;
    struct AppPointer pointer = {.x = var.xres/2, .y = var.yres/2};
    struct sigaction resume_action={0};
    resume_action.sa_handler=on_resume;
    sigemptyset(&resume_action.sa_mask);
    sigaction(SIGCONT,&resume_action,NULL);
    bool fitted=false;
    // The J36 simplefb mmap is write-combined scanout memory. Keep a single
    // mapping for the foreground process and retain pwrite for other layouts.
    uint64_t visible_end = ((uint64_t)var.yoffset + var.yres - 1) * fix.line_length
                         + ((uint64_t)var.xoffset + var.xres) * 4;
    char *mapped = NULL;
    if (visible_end <= fix.smem_len) {
        void *memory = mmap(NULL, (size_t)visible_end, PROT_WRITE, MAP_SHARED, fb, 0);
        if (memory != MAP_FAILED) mapped = memory;
    }
    uint64_t next_window_check = 0;
    uint64_t next_startup_sample = 0;
    const bool restartable = (guest && android) || debug_apk;
    const bool guest_display = windows_session || restartable;
    uint64_t empty_since = 0;
    const unsigned startup_limit = windows_session ? 180000 : restartable ? 105000 : 75000;
    uint64_t startup_deadline = monotonic_ms() + startup_limit, missing_since = 0;
    unsigned long resident_high_water = 0;
    uint64_t next_resolver_check = 0;
    int result=1,status;
    if(app<0) perror("Application fork");
    struct timespec previous_time;
    clock_gettime(CLOCK_MONOTONIC, &previous_time);
    unsigned input_frames = 0;
    if(app>0) for(;;) {
        if (!presented && !paused && monotonic_ms() >= startup_deadline) {
            fprintf(stderr,"Application startup timed out before its first presented frame\n");
            result=124;
            break;
        }
        if (resolver_directory >= 0 && monotonic_ms() >= next_resolver_check) {
            refresh_resolver(resolver_directory,"/tmp/resolv.conf");
            next_resolver_check = monotonic_ms() + 1000;
        }
        if ((input_watch >= 0 && inputs_changed(&input_watch)) ||
            ((input_watch < 0 || retry_inputs) && input_frames++ % 15 == 0)) {
            uint64_t start = measure_frames ? monotonic_ms() : 0;
            count = refresh_inputs(input_directory, gamepads, inputs, count, &retry_inputs);
            if (measure_frames)
                fprintf(stderr,"Diamond input discovery %llu ms devices=%u retry=%d\n",
                        (unsigned long long)(monotonic_ms() - start), count, retry_inputs);
        }
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        float dt = (float)(now.tv_sec - previous_time.tv_sec) +
                   (float)(now.tv_nsec - previous_time.tv_nsec) / 1000000000.f;
        previous_time = now;
        if (dt > 0.05f) dt = 0.05f;
        if(app > 0 && waitpid(app,&status,WNOHANG)==app) {
            app=-1; /* reaped: do not signal a recycled PID during cleanup */
            result=WIFEXITED(status)?WEXITSTATUS(status):WIFSIGNALED(status)?128+WTERMSIG(status):1;
            if (WIFSIGNALED(status)) fprintf(stderr,"Application terminated by signal %d\n",WTERMSIG(status));
            else fprintf(stderr,"Application exit code %d\n",result);
            if (!windows_session || result != 0) break;
            next_window_check = 0;
        }
        if(terminated(server)) { fprintf(stderr,"Xvfb exited while application was running\n"); server=-1; break; }
        bool was_paused = paused;
        enum control_status control = control_input(display,app,inputs,count,&paused,fb,has_frame);
        if (control != CONTROL_READY) {
            if (control == CONTROL_CLOSED) result = 0;
            else fprintf(stderr,"Application control or scanout handoff failed\n");
            break;
        }
        if (paused) {
            pointer.until = 0;
            timing = (struct frame_timing){0};
            if (!presented) startup_deadline=monotonic_ms()+startup_limit;
            missing_since=empty_since=0;
            struct input_event ignored;
            for (unsigned i=0; i<count; i++)
                for (unsigned n=0; n<512 && read(inputs[i].fd,&ignored,sizeof ignored)==sizeof ignored; n++) {}
            usleep(16000);
            continue;
        }
        if (was_paused) redraw=true;
        if (launcher_mode(&input_control[0], &selecting) || (launcher && was_paused)) {
            // A held launcher action cannot click into a new window. Do the
            // same in reverse so a child's final input cannot open a tile.
            discard_input(display, inputs, count);
            capture_held_input(inputs, count);
            pointer.until = 0;
            redraw = true;
        }
        if (display_events(display,(browser || xbox || compat) ? &wm : NULL,damage ? event_base+XDamageNotify : -1,&next_window_check)) {
            XDamageSubtract(display,damage,None,None);
            redraw=true;
        }
        if (keyboard_fd >= 0) update_keyboard(display);
        if (fitted && (ime.android || ime.windows)) {
            diamond_ime_poll(&ime, display);
            if (ime.pending) {
                char message[] = {'K', ime.pending, '\n'};
                if (send(STDIN_FILENO, message, sizeof message, MSG_NOSIGNAL | MSG_DONTWAIT) == sizeof message)
                    ime.pending = 0;
            }
        }
        if (browser && !keyboard_open && fitted) browser_keyboard_request();
        else if (keyboard_open) unlink("/tmp/home/keyboard-request");
        if ((browser || xbox || compat || windows_session) && monotonic_ms() >= next_window_check) {
            bool visible = windows_session ? windows_window_visible(display, root) : fit_browser_window(display, root);
            if (visible && !fitted) redraw = true;
            fitted = visible;
            // Map/unmap events schedule an immediate check on the private
            // display. A slow fallback avoids polling every Wine helper.
            next_window_check = monotonic_ms() + (!fitted ? 100 : windows_session ? 2000 : 250);
        }
        if (windows_session && windows_session_finished(app > 0, fitted, monotonic_ms(), &empty_since)) break;
        if(resumed) {
            resumed=0;
            redraw=true;
            struct input_event event;
            for(unsigned i=0;i<count;i++) {
                for(unsigned n=0;n<512 && read(inputs[i].fd,&event,sizeof event)==sizeof event;n++) {}
                if (inputs[i].pad) {
                    for (unsigned axis = 0; axis < 2; axis++)
                        if (ioctl(inputs[i].fd, EVIOCGABS(axis == 0 ? ABS_X : ABS_Y), &inputs[i].axes[axis]) >= 0) {
                            float value = stick_value(&inputs[i].axes[axis], inputs[i].axes[axis].value);
                            if (axis == 0) inputs[i].x = value; else inputs[i].y = value;
                        }
                }
            }
            if(browser || compat) for (unsigned button = 1; button <= 3; button++)
                XTestFakeButtonEvent(display,button,False,CurrentTime);
            if (launcher) capture_held_input(inputs, count);
            pointer.until = 0;
        }
        if (video!=MAP_FAILED && video_acquire(video,&video_front)) {
            video_active=true;
            redraw=true;
        }
        if (!browser && !xbox && !compat && !windows_session && !fitted) fitted=media_window_ready(display,root);
        // Once the installer has drawn, a window gap is not a cold start.
        // Keep ownership, controls, overlays, and the dashboard heartbeat.
        bool windows_gap = windows_session && presented && !fitted;
        if (!fitted && !video_active && !windows_gap) {
            // Android can replace its process and X window during setup. Hand
            // scanout back for the splash until the new window really draws.
            if (restartable && presented) {
                uint64_t now=monotonic_ms();
                if (!missing_since) missing_since=now;
                if (now-missing_since>=350 && send(STDIN_FILENO,"R\n",2,MSG_NOSIGNAL|MSG_DONTWAIT)==2) {
                    flock(fb,LOCK_UN);
                    presented=reported=has_frame=false;
                    redraw=true;
                    resident_high_water=last_heartbeat=0;
                    startup_deadline=now+startup_limit;
                }
            }
            if (app > 0 && !presented && (browser || xbox || compat) && monotonic_ms() >= next_startup_sample) {
                next_startup_sample = monotonic_ms() + 1000;
                unsigned long pages = startup_resident_pages(app);
                if (pages > resident_high_water) {
                    resident_high_water = pages;
                    (void)send(STDIN_FILENO,"L\n",2,MSG_NOSIGNAL|MSG_DONTWAIT);
                }
            }
            if (guest_display && damage) wait_for_game_damage(display, NULL, 0);
            else usleep(16000);
            continue;
        }
        missing_since=0;
        if (!has_frame) {
            if (flock(fb,LOCK_EX|LOCK_NB)<0) {
                if (errno==EWOULDBLOCK || errno==EINTR) { usleep(5000); continue; }
                perror("Application scanout lock"); break;
            }
            has_frame=true;
        }
        bool pointer_mode = (browser || compat || debug_windows) && !selecting && !keyboard_open;
        uint64_t input_time = monotonic_ms();
        if (!pointer_mode || notification_captured) pointer.until = 0;
        send_input(display,inputs,count,notification_captured,pointer_mode ? &pointer : NULL,
                   selecting,gamepad_only || keyboard_open,android || debug_apk,
                   var.xres,var.yres,dt,input_time);
        if ((windows_apps>=0 || task_launcher) && launcher_buttons>=0) {
            char request[PATH_MAX+2], id[65], extra;
            unsigned long long generation;
            ssize_t n=recv(launcher_buttons,request,sizeof request-1,MSG_DONTWAIT|MSG_TRUNC);
            if (task_launcher && n>1 && n<=PATH_MAX && request[0]=='G' &&
                !memchr(request,'\n',n) && !memchr(request,'\r',n) && !memchr(request,0,n)) {
                request[n]='\n';
                if (send(STDIN_FILENO,request,n+1,MSG_NOSIGNAL)!=n+1) break;
            } else if (windows_apps>=0 && n>0 && n<96 && (request[0]=='U' || (unified && request[0]=='V'))) {
                request[n]=0;
                bool valid=input_time<launcher_removal_until && !memchr(request,0,n) &&
                    sscanf(request+1,"%llu %64s%c",&generation,id,&extra)==2;
                launcher_removal_until=0;
                bool ok=valid && !deployment_uninstall(windows_apps,id,generation,
                    request[0]=='V' ? DEBUG_APP_LINUX : DEBUG_APP_WINDOWS);
                (void)send(launcher_buttons,ok ? "K" : "E",1,MSG_NOSIGNAL);
            }
        }
        bool show_buttons = !debug_app && !xbox && !compat && !browser && !camera && !neogeo && !books && !music_controls && (media_paused || monotonic_ms() < controls_until);
        bool active_overlay=show_buttons || keyboard_open || notification_pixels || monotonic_ms()<volume_until;
        if(notification_changed || notification_ack_pending){redraw=true;notification_changed=false;}
        bool cursor_visible = input_time < pointer.until;
        bool cursor_moved = pointer_changed(cursor_visible, last_cursor, pointer.x, pointer.y, last_x, last_y);
        bool game_damage = (debug_app || guest_display) && damage && !video_active;
        if (!active_overlay && !last_overlay && !notification_ack_pending &&
            (windows_gap || (presented && (damage || video_active) && !redraw && !cursor_moved))) {
            heartbeat(&last_heartbeat);
            if (game_damage)
                wait_for_game_damage(display, inputs, count);
            else
                usleep(8000);
            continue;
        }
        struct timespec copy_start;
        if (measure_frames) clock_gettime(CLOCK_MONOTONIC, &copy_start);
        XImage *image=overlay;
        // A plain guest frame already has the verified XWD pixel format.
        // Copy once to mapped scanout. Never hold the X server over blocking
        // framebuffer I/O. Composited frames still use the scratch image.
        bool direct = direct_guest_frame(guest_display, video_active, mapped, scan.pixels,
                                         active_overlay, cursor_visible);
        if (direct || (video_active && !active_overlay)) {
            if (direct) {
                XGrabServer(display);
                XSync(display,False);
            }
            bool copied = direct
                ? present_frame(fb,mapped,scan.pixels,scan.stride,&var,&fix)
                : present_frame(fb,mapped,(const char *)video_slot(video,video_front,video_bytes),var.xres*4,&var,&fix);
            if (direct) {
                XUngrabServer(display);
                XFlush(display);
            }
            if (copied) {
                last_cursor=false;
                acknowledge_notification();
                presented=true;
                heartbeat(&last_heartbeat);
                last_overlay=false;
                redraw=false;
            }
            image=NULL;
        } else if (video_active && overlay && overlay->bytes_per_line==(int)var.xres*4) {
            memcpy(overlay->data,video_slot(video,video_front,video_bytes),video_bytes);
        } else if (image && image->bits_per_pixel == 32 && image->bytes_per_line >= (int)var.xres*4) {
            // SDL can update the Xvfb pixmap while it is being copied. Hold
            // the server only for the RAM copy, then let decoding continue.
            XGrabServer(display);
            XSync(display,False);
            if ((size_t)image->bytes_per_line == scan.stride && scan.stride == (size_t)var.xres*4)
                memcpy(image->data,scan.pixels,scan.stride*var.yres);
            else for (unsigned y=0; y<var.yres; ++y)
                memcpy(image->data+(size_t)y*image->bytes_per_line,scan.pixels+(size_t)y*scan.stride,(size_t)var.xres*4);
            XUngrabServer(display);
            XFlush(display);
        } else {
            image=XGetImage(display,root,0,0,var.xres,var.yres,AllPlanes,ZPixmap);
        }
        if(image) {
            if(image->bits_per_pixel==32 && image->red_mask==0xff0000 && image->green_mask==0xff00 && image->blue_mask==0xff) {
                if(cursor_visible) draw_cursor(image,pointer.x,pointer.y);
                if (show_buttons) draw_media_controls(image,x11_button_span,image->width,image->height,media_focus,media_paused,true);
                draw_keyboard(image);
                draw_volume(image);
                bool notification_drawn=draw_notification(image);
                if (present_frame(fb, mapped, image->data, (size_t)image->bytes_per_line, &var, &fix)) {
                    if(notification_drawn)acknowledge_notification();
                    if (measure_frames) {
                        struct timespec complete;
                        clock_gettime(CLOCK_MONOTONIC, &complete);
                        record_frame(&timing, timestamp_us(&copy_start), timestamp_us(&complete));
                    }
                    presented=true;
                    heartbeat(&last_heartbeat);
                    redraw=false;
                    last_overlay=active_overlay;
                    last_x=pointer.x;
                    last_y=pointer.y;
                    last_cursor=cursor_visible;
                }
            }
            if (image != overlay) XDestroyImage(image);
        }
        if (presented && !reported) {
            const uint64_t now=monotonic_ms();
            fprintf(stderr,"Diamond first frame (ms): setup=%lu display=%lu app=%lu total=%lu\n",
                (unsigned long)(display_at-started_at),(unsigned long)(app_at-display_at),
                (unsigned long)(now-app_at),(unsigned long)(now-started_at));
            reported=true;
        }
        // A game already paces its X11 submissions. Wait for the next one
        // without imposing a second, drifting 60 Hz clock after each copy.
        if (game_damage && presented && !redraw && !active_overlay) {
            wait_for_game_damage(display, inputs, count);
            continue;
        }
        // Budget the whole frame, including the X11 round trip and scanout.
        struct timespec end;
        clock_gettime(CLOCK_MONOTONIC,&end);
        int64_t spent=(end.tv_sec-now.tv_sec)*1000000LL+(end.tv_nsec-now.tv_nsec)/1000;
        if (spent<16667) usleep((useconds_t)(16667-spent));
    }
    /* Every exit path reaps its application before releasing the X server. */
    if(app>0) terminate_child(app,SIGTERM);
    if(input_control[0]>=0) close(input_control[0]);
    if(launcher_buttons>=0) close(launcher_buttons);
    if(windows_apps>=0) close(windows_apps);
    for (unsigned i = 0; i < count; i++) close_input(&inputs[i], gamepads);
    if (gamepads >= 0) close(gamepads);
    if (input_directory >= 0) close(input_directory);
    if (input_watch >= 0) close(input_watch);
    if (resolver_directory >= 0) close(resolver_directory);
    if(video!=MAP_FAILED) munmap(video,video_mapping_size(var.xres,var.yres));
    if(video_fd>=0) close(video_fd);
    if(overlay) XDestroyImage(overlay);
    free(keyboard_pixels);
    free(notification_pixels);
    if(notification_fd>=0)close(notification_fd);
    if(host_devices>=0)close(host_devices);
    if(virtual_devices>=0)close(virtual_devices);
    if(mapped) munmap(mapped,(size_t)visible_end);
    if(scan.pixels) munmap(scan.mapping,scan.length);
    if(server>0) { XCloseDisplay(display); terminate_child(server,SIGTERM); }
    return result;
}
