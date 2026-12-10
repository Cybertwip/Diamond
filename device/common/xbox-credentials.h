/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
 * Xbox credentials live below a root-only, verified data directory. Only
 * the Xbox mount namespace receives the private directory, never USB media.
 * This is filesystem access control, not encryption at rest.
 */
#ifndef DIAMOND_XBOX_CREDENTIALS_H
#define DIAMOND_XBOX_CREDENTIALS_H
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <unistd.h>
static bool diamond_bind_xbox_credentials(const char *parent_path, const char *destination,
                                          uid_t uid, bool persistent) {
    int parent=open(parent_path,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if(parent<0)return false;
    struct stat root, run, data;
    if(fstat(parent,&root)||stat("/run",&run)||root.st_uid!=0||(root.st_mode&077)||
       (persistent&&root.st_dev==run.st_dev)) {close(parent);return false;}
    bool created=mkdirat(parent,"xbox-credentials",0700)==0;
    if(!created&&errno!=EEXIST){close(parent);return false;}
    int fd=openat(parent,"xbox-credentials",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    close(parent);
    if(fd<0)return false;
    bool valid=!fstat(fd,&data)&&data.st_dev==root.st_dev&&!(data.st_mode&077)&&
        (created?data.st_uid==0:data.st_uid==uid);
    if(valid&&created)valid=!fchown(fd,uid,uid)&&!fchmod(fd,0700);
    if(!valid){close(fd);return false;}
    char source[64];snprintf(source,sizeof source,"/proc/self/fd/%d",fd);
    bool bound=mount(source,destination,NULL,MS_BIND,NULL)==0;
    if(bound&&mount(NULL,destination,NULL,MS_BIND|MS_REMOUNT|MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL)){
        /* Never launch into a credential directory with unknown mount flags. */
        if(umount2(destination,MNT_DETACH)) {perror("Xbox credential mount detach");_exit(126);}
        bound=false;
    }
    close(fd);return bound;
}
#endif
