/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Linux integration test. Run as root in a private mount namespace with
 * a disposable working directory. No board storage or Wine is required. */
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <assert.h>
#include <grp.h>
#include <sched.h>
#include <sys/wait.h>
#include "debug-app.h"
#undef DEBUG_APPS
#define DEBUG_APPS "apps"
#include "debug-windows-view.h"

static void write_file(const char *name,const char *text)
{
    int fd=open(name,O_WRONLY|O_CREAT|O_TRUNC|O_NOFOLLOW,0644);
    assert(fd>=0 && write(fd,text,strlen(text))==(ssize_t)strlen(text));
    close(fd);
}

int main(void)
{
    assert(geteuid()==0 && !unshare(CLONE_NEWNS));
    assert(!mount(NULL,"/",NULL,MS_PRIVATE|MS_REC,NULL));
    char dir[]="view-test-XXXXXX";
    assert(mkdtemp(dir) && !mount("test",dir,"tmpfs",MS_NODEV|MS_NOSUID,"size=1m,mode=0755"));
    assert(!chdir(dir));
    umask(0022);
    assert(!mkdir("apps",0755) && !mkdir("apps/HALO",0755) && !mkdir("apps/HALO/bin",0755));
    write_file("apps/HALO/" DEBUG_KIND,"windows\n");
    write_file("apps/HALO/" DEBUG_ENTRY,"bin/HALO CE.exe");
    write_file("apps/HALO/bin/HALO CE.exe","payload");
    int apps=view_directory(AT_FDCWD,DEBUG_APPS), view=windows_view_open(apps);
    assert(view>=0 && !windows_view_update(apps,view,"HALO"));
    /* Simulate a package from an older image and preserve its file inodes. */
    assert(!chmod("apps/.windows/HALO",0755) && !chmod("apps/.windows/HALO/bin",0755));
    int lease=-1;
    assert(bind_windows_entry("Installed",WINDOWS_MOUNT "/../file.exe",&lease)<0);
    assert(!bind_windows_entry("Installed","/volumes/SD/windows/demo.exe",&lease) && lease<0);
    assert(!bind_windows_entry("Installed",WINDOWS_MOUNT "/HALO/bin/HALO CE.exe",&lease));
    assert(lease>=0 && (fcntl(lease,F_GETFD)&FD_CLOEXEC));
    int other=view_directory(view,"HALO");
    assert(other>=0 && flock(other,LOCK_EX|LOCK_NB)<0 && errno==EWOULDBLOCK);
    char entry[1024];
    int exe=installed_executable(lease,entry,sizeof entry);
    struct stat before,after;
    assert(exe>=0 && !fstat(exe,&before) && !stat("apps/HALO/bin/HALO CE.exe",&after));
    assert(before.st_ino==after.st_ino && before.st_dev==after.st_dev);
    close(exe);
    pid_t child=fork();
    assert(child>=0);
    if (!child) {
        assert(!setgroups(0,NULL) && !setgid(65534) && !setuid(65534));
        assert(!chdir("Installed/HALO"));
        assert(unlink(DEBUG_ENTRY)<0 && rename("bin","other")<0);
        assert(!chdir("bin"));
        assert(open("HALO CE.exe",O_WRONLY)<0 && unlink("HALO CE.exe")<0);
        assert(!mkdir("HALO CE [Portable]",0755) && !chdir("HALO CE [Portable]"));
        write_file("background.jpg","first");
        write_file("background.jpg","second");
        assert(!mkdir("content",0755) && !mkdir("content/Gallery",0755));
        write_file("content/Gallery/editbox480.PNG","image");
        _exit(0);
    }
    int status;
    assert(waitpid(child,&status,0)==child && WIFEXITED(status) && WEXITSTATUS(status)==0);
    assert(access("apps/HALO/bin/HALO CE [Portable]",F_OK)<0);
    close(lease);
    assert(!flock(other,LOCK_EX|LOCK_NB));
    close(other);
    assert(!windows_view_update(apps,view,"HALO"));
    assert(!stat("apps/.windows/HALO/bin/HALO CE [Portable]/background.jpg",&after) && after.st_size==6);
    close(view);
    close(apps);
    puts("Writable Windows deployment, protected input, lease and relaunch passed");
    return 0;
}
