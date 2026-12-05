// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/wait.h>
#include <unistd.h>
#include <libavutil/mem.h>
#include <libavutil/sha.h>

#define CACHE "/tmp/media-cache"
#define PROGRESS "/tmp/runtime/video-progress"
#define MIB (1024ULL * 1024)

static int run(char *const args[], int output, uint64_t limit)
{
    pid_t parent = getpid(), pid = fork();
    if (pid < 0) return -1;
    if (pid == 0) {
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent) _exit(1);
        if (output >= 0 && dup2(output, STDOUT_FILENO) < 0) _exit(1);
        if (limit) {
            struct rlimit64 max = {limit, limit};
            if (setrlimit64(RLIMIT_FSIZE, &max)) _exit(1);
        }
        execv(args[0], args);
        _exit(127);
    }
    int status;
    while (waitpid(pid, &status, 0) < 0) if (errno != EINTR) return -1;
    return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}

struct video { unsigned width, height; double fps, duration; };

static struct video probe(char *input)
{
    struct video v = {0};
    FILE *out = tmpfile();
    if (!out) return v;
    char *args[] = {"/usr/bin/ffprobe", "-v", "error", "-select_streams", "V:0",
        "-show_entries", "stream=width,height,avg_frame_rate:format=duration",
        "-of", "default=noprint_wrappers=1", input, NULL};
    if (!run(args, fileno(out), 0)) {
        rewind(out);
        char line[128];
        while (fgets(line, sizeof line, out)) {
            unsigned n, d;
            if (sscanf(line, "avg_frame_rate=%u/%u", &n, &d) == 2 && d) v.fps = (double)n / d;
            else if (!strncmp(line, "width=", 6)) v.width = strtoul(line+6, NULL, 10);
            else if (!strncmp(line, "height=", 7)) v.height = strtoul(line+7, NULL, 10);
            else if (!strncmp(line, "duration=", 9)) v.duration = strtod(line+9, NULL);
        }
    }
    fclose(out);
    return v;
}

static bool cache_name(char *name, size_t size, char *input, char *width, char *height, int progress)
{
    int fd = open(input, O_RDONLY|O_CLOEXEC);
    struct AVSHA *sha = av_sha_alloc();
    bool ok = fd >= 0 && sha && av_sha_init(sha, 256) == 0;
    unsigned char digest[32], buf[65536];
    unsigned blocks = 0;
    while (ok) {
        ssize_t n = read(fd, buf, sizeof buf);
        if (n < 0 && errno == EINTR) continue;
        if (!n) break;
        if (n < 0) { ok = false; break; }
        av_sha_update(sha, buf, n);
        if (++blocks % 64 == 0) futimens(progress, NULL);
    }
    if (fd >= 0) close(fd);
    if (ok) {
        av_sha_final(sha, digest);
        char hex[65];
        for (unsigned i=0; i<sizeof digest; ++i) snprintf(hex+2*i, 3, "%02x", digest[i]);
        ok = snprintf(name, size, "v1-%sx%s-%s.mkv", width, height, hex) < (int)size;
    }
    av_free(sha);
    return ok;
}

// Keep free space for the system and leave only completed, reusable files.
// The directory lock covers eviction and rename. An active player keeps an fd.
static uint64_t make_space(int dir, double seconds)
{
    struct statvfs fs;
    if (fstatvfs(dir, &fs)) return 0;
    uint64_t total = (uint64_t)fs.f_blocks * fs.f_frsize;
    uint64_t capacity = total/4, reserve = total/20;
    if (reserve < 32*MIB) reserve = 32*MIB;
    if (reserve > 256*MIB) reserve = 256*MIB;
    if (capacity > 4096*MIB) capacity = 4096*MIB;
    uint64_t wanted = seconds > 0 && seconds < 86400 ? (uint64_t)(seconds*300000) + 8*MIB : 64*MIB;
    if (wanted > capacity) return 0;
    for (;;) {
        uint64_t used = 0;
        char oldest[NAME_MAX+1] = "";
        time_t age = 0;
        DIR *entries = opendir(CACHE);
        if (!entries) return 0;
        struct dirent *entry;
        while ((entry = readdir(entries))) {
            const char *n = entry->d_name;
            if (!strncmp(n, ".partial-", 9)) { unlinkat(dir,n,0); continue; }
            if (strncmp(n, "v1-", 3) || !strstr(n, ".mkv")) continue;
            struct stat st;
            if (fstatat(dir,n,&st,AT_SYMLINK_NOFOLLOW) || !S_ISREG(st.st_mode)) continue;
            used += st.st_size;
            if (!*oldest || st.st_mtime < age) { strcpy(oldest,n); age=st.st_mtime; }
        }
        closedir(entries);
        if (fstatvfs(dir,&fs)) return 0;
        uint64_t free_bytes = (uint64_t)fs.f_bavail * fs.f_frsize;
        uint64_t limit = free_bytes > reserve ? free_bytes-reserve : 0;
        if (used >= capacity) limit=0;
        else if (limit > capacity-used) limit=capacity-used;
        if (limit >= wanted) return limit;
        if (!*oldest || unlinkat(dir,oldest,0)) return 0;
    }
}

static int cached_video(int dir, char *input, char *width, char *height, struct video v, int progress)
{
    char name[128];
    if (!cache_name(name, sizeof name, input, width, height, progress) || flock(dir,LOCK_EX)) return -1;
    int fd = openat(dir,name,O_RDONLY|O_NOFOLLOW);
    if (fd >= 0) { futimens(fd,NULL); fprintf(stderr,"Media: playing cached video\n"); return fd; }
    uint64_t limit = make_space(dir,v.duration);
    char temp[] = CACHE "/.partial-XXXXXX";
    if (!limit || (fd = mkstemp(temp)) < 0) return -1;
    close(fd);
    char filter[192];
    snprintf(filter,sizeof filter,"%sscale=w='min(iw,%s)':h='min(ih,%s)':force_original_aspect_ratio=decrease:force_divisible_by=2:flags=fast_bilinear",
             v.fps > 30 ? "fps=30," : "", width, height);
    char *args[] = {"/usr/bin/ffmpeg","-nostdin","-v","error","-y","-progress",PROGRESS,
        "-threads","3","-i",input,"-map","0:V:0","-map","0:a:0?","-vf",filter,
        "-filter_threads","1","-c:v","mpeg4","-pix_fmt","yuv420p","-threads","2",
        "-q:v","4","-bf","0","-fps_mode","vfr","-enc_time_base","1:1000",
        "-c:a","copy","-f","matroska",temp,NULL};
    fprintf(stderr,"Media: preparing %ux%u %.2f fps for %sx%s scanout\n",v.width,v.height,v.fps,width,height);
    if (run(args,-1,limit) == 0 && !renameat(AT_FDCWD,temp,dir,name)) return openat(dir,name,O_RDONLY|O_NOFOLLOW);
    unlink(temp);
    return -1;
}

int main(int argc, char **argv)
{
    if (argc != 4) return 2;
    char *input=argv[1], *width=argv[2], *height=argv[3];
    unsigned w=atoi(width), h=atoi(height);
    if (!w || !h || w>4096 || h>4096) return 2;
    struct video v=probe(input);
    char descriptor[64], filter[160];
    if ((uint64_t)v.width*v.height > (uint64_t)w*h || v.fps > 36) {
        int dir=open(CACHE,O_DIRECTORY|O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
        if (dir>=0) {
            int progress=open(PROGRESS,O_CREAT|O_WRONLY|O_CLOEXEC|O_NOFOLLOW,0600);
            int fd=cached_video(dir,input,width,height,v,progress);
            if (progress>=0) close(progress);
            unlink(PROGRESS);
            close(dir);
            if (fd>=0) {
                snprintf(descriptor,sizeof descriptor,"/proc/self/fd/%d",fd);
                input=descriptor;
            } else fprintf(stderr,"Media: playing source directly\n");
        }
    }
    snprintf(filter,sizeof filter,"scale=w='min(iw,%u)':h='min(ih,%u)':force_original_aspect_ratio=decrease:flags=fast_bilinear,format=bgra",w,h);
    execl("/usr/bin/ffplay","ffplay","-noborder","-left","0","-top","0","-x",width,"-y",height,
          "-vf",filter,"-sync","audio","-framedrop","-threads","3","-filter_threads","1",
          "-af","aresample=48000,aformat=channel_layouts=stereo,volume=6dB,alimiter=limit=0.96:level=0","-loglevel","warning",
          "-autoexit",input,(char *)NULL);
    perror("Media player"); return 127;
}
