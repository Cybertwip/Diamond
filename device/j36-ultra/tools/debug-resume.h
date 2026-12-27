// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#ifndef DIAMOND_DEBUG_RESUME_H
#define DIAMOND_DEBUG_RESUME_H

/* One short-lived, private generation per bridge process. Only the same
 * authenticated host, app, type and exact manifest can reclaim it. A reboot
 * closes the descriptor and the existing .mixdbg-pkg- sweep removes it. */
#define DEBUG_PART ".mixdbg-part"
#define DEBUG_CHUNK_BYTES (1024U*1024U)
#ifndef DEBUG_RESUME_SECONDS
#define DEBUG_RESUME_SECONDS 300
#endif
static struct package_upload paused;
static time_t pause_until;

static time_t resume_time(void)
{
    struct timespec now;
    return clock_gettime(CLOCK_MONOTONIC,&now) ? 0 : now.tv_sec;
}

static void suspend_package(struct package_upload *pkg)
{
    if (!*pkg->signature || !pkg->has_progress) {
        discard_package(pkg);
        return;
    }
    close_data_pipe(pkg);
    discard_package(&paused);
    paused=*pkg;
    *pkg=(struct package_upload){0};
    pause_until=resume_time()+DEBUG_RESUME_SECONDS;
}

static int resume_package(int fd, struct package_upload *pkg, const char *apps,
                          const char *owner, char *args)
{
    char *kind_name=strsep(&args," ");
    char *signature=strsep(&args," ");
    enum debug_app_kind kind=!strcmp(kind_name,"linux") ? DEBUG_APP_LINUX :
        !strcmp(kind_name,"windows") ? DEBUG_APP_WINDOWS :
        !strcmp(kind_name,"apk") ? DEBUG_APP_APK : DEBUG_APP_INVALID;
    if (!*owner || kind==DEBUG_APP_INVALID || !args || !app_name(args) ||
        strlen(signature)!=64 || strspn(signature,"0123456789abcdef")!=64)
        return v2_reply(fd,"ERR","Invalid package manifest");
    discard_package(pkg);
    if (*paused.path && resume_time()<pause_until && !strcmp(paused.owner,owner) &&
        !strcmp(paused.signature,signature) && paused.kind==kind && !strcmp(paused.id,args)) {
        *pkg=paused;
        paused=(struct package_upload){0};
    } else {
        discard_package(&paused);
        if (begin_package(pkg,apps,args,kind)) return v2_reply(fd,"ERR",strerror(errno));
        strcpy(pkg->signature,signature);
        strcpy(pkg->owner,owner);
    }
    return v2_reply(fd,"OK","");
}

static int begin_blob(int fd, struct package_upload *pkg, char *args)
{
    char *end;
    errno=0;
    uint64_t size=strtoull(args,&end,10);
    if (!*pkg->signature || !size || errno || size>INT64_MAX || *args<'0' || *args>'9' ||
        *end!=' ' || strlen(end+1)!=64 || strspn(end+1,"0123456789abcdef")!=64)
        return v2_reply(fd,"ERR","Invalid file digest");
    if (pkg->hash) {
        if (pkg->length!=size || strcmp(pkg->digest,end+1))
            return v2_reply(fd,"ERR","File changed during upload");
    } else {
        int dir=directory_at(AT_FDCWD,pkg->path,0);
        if (dir<0) return v2_reply(fd,"ERR",strerror(errno));
        /* Never append to a previously installed hard-linked file. */
        void *hash=malloc(crypto_hash_sha256_statebytes());
        int part=hash ? openat(dir,DEBUG_PART,O_CREAT|O_EXCL|O_NOFOLLOW|O_WRONLY|O_CLOEXEC,0600) : -1;
        int error=errno;
        close(dir);
        if (part<0) { free(hash); return v2_reply(fd,"ERR",strerror(error)); }
        pkg->part=part;
        pkg->hash=hash;
        crypto_hash_sha256_init(hash);
        strcpy(pkg->digest,end+1);
        pkg->length=size;
        pkg->offset=0;
    }
    char text[32];
    snprintf(text,sizeof text,"%llu",(unsigned long long)pkg->offset);
    return v2_reply(fd,"OK",text);
}

static int receive_chunk(int fd, struct package_upload *pkg, char *args, int lan)
{
    char *end;
    errno=0;
    unsigned long size=strtoul(args,&end,10);
    if (!pkg->hash || errno || !size || size>DEBUG_CHUNK_BYTES || size>pkg->length-pkg->offset ||
        *args<'0' || *args>'9' || *end!=' ' || end[1]<'0' || end[1]>'9')
        return v2_reply(fd,"ERR","Invalid byte count");
    uint64_t offset=strtoull(end+1,&end,10);
    if (errno || *end || offset!=pkg->offset) return v2_reply(fd,"ERR","Invalid upload offset");
    if (lan && pkg->data_pid<=0) return v2_reply(fd,"ERR","LAN data interrupted");
    int data=lan ? pkg->data_fd : fd;
    /* Absorb a bounded frame before touching the card. A short frame
     * cannot change the accepted prefix or its incremental digest. */
    static unsigned char block[DEBUG_CHUNK_BYTES];
    if (v2_header(fd,"READY",0)) return -1;
    uint32_t crc;
    for (size_t pos=0;pos<size;) {
        size_t n=size-pos>32768 ? 32768 : size-pos;
        if (receive_exact(data,block+pos,n)) goto interrupted;
        pos+=n;
    }
    if (receive_exact(data,&crc,sizeof crc)) goto interrupted;
    if (~checksum(~0u,block,size)!=ntohl(crc)) return v2_reply(fd,"ERR",strerror(EBADMSG));
    for (size_t pos=0;pos<size;) {
        ssize_t n=pwrite(pkg->part,block+pos,size-pos,offset+pos);
        if (n<0 && errno==EINTR) continue;
        if (n<=0) {
            int error=n<0 ? errno : EIO;
            discard_package(pkg);
            return v2_reply(fd,"ERR",strerror(error));
        }
        pos+=n;
    }
    crypto_hash_sha256_update(pkg->hash,block,size);
    pkg->offset+=size;
    pkg->has_progress=1;
    /* Begin writeback while the next transfer is in flight. Publication
     * still waits for the generation's syncfs in commit_package(). */
    (void)sync_file_range(pkg->part,offset,size,SYNC_FILE_RANGE_WRITE);
    return v2_reply(fd,"OK","");
interrupted:
    if (!lan) return -1;
    close_data_pipe(pkg);
    return v2_reply(fd,"ERR","LAN data interrupted");
}

static int finish_blob(int fd, struct package_upload *pkg, char *path)
{
    if (!pkg->hash || pkg->offset!=pkg->length)
        return v2_reply(fd,"ERR","Incomplete upload");
    unsigned char digest[32];
    char text[65];
    crypto_hash_sha256_final(pkg->hash,digest);
    for (size_t i=0;i<sizeof digest;i++) snprintf(text+2*i,3,"%02x",digest[i]);
    int error=strcmp(text,pkg->digest) ? EBADMSG : 0;
    if (!error) {
        char *leaf;
        int parent=file_parent(pkg->path,path,&leaf,0755);
        int dir=parent<0 ? -1 : directory_at(AT_FDCWD,pkg->path,0);
        /* Catch delayed SD write errors before marking a file reusable. */
        if (dir<0 || fdatasync(pkg->part) || fchmod(pkg->part,0644) ||
            renameat(dir,DEBUG_PART,parent,leaf)) error=errno;
        else (void)fsetxattr(pkg->part,"user.diamond.sha256",text,64,0);
        if (parent>=0) close(parent);
        if (dir>=0) close(dir);
    }
    if (error) {
        discard_package(pkg);
        return v2_reply(fd,"ERR",strerror(error));
    }
    close(pkg->part);
    free(pkg->hash);
    pkg->hash=NULL;
    pkg->offset=0;
    return v2_reply(fd,"OK","");
}

#endif
