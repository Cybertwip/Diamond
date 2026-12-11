/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#ifndef DIAMOND_CAMERA_DEVICE_H
#define DIAMOND_CAMERA_DEVICE_H
#include "android-sd.h"

/* Called only by Camera's supervisor, inside its private mount namespace.
 * Copy device identities, never bind the system's /dev or grant the session
 * write access to camera settings outside V4L2. Opening a camera is the app's
 * explicit job, not something performed by the dashboard or at boot. */
static inline unsigned diamond_camera_nodes(const char *root, uid_t user)
{
    unsigned count=0;
    for (unsigned i=0;i<64;i++) {
        char source[32],target[PATH_MAX];
        struct stat st;
        snprintf(source,sizeof source,"/dev/video%u",i);
        if (lstat(source,&st) || !S_ISCHR(st.st_mode) || major(st.st_rdev)!=81) continue;
        if (snprintf(target,sizeof target,"%s%s",root,source)>=(int)sizeof target) continue;
        if (mknod(target,S_IFCHR|0600,st.st_rdev)) continue;
        if (chown(target,user,user) || chmod(target,0600)) { unlink(target); continue; }
        count++;
    }
    return count;
}

/* No internal or temporary output fallback. The existing SD selector
 * distinguishes physical removable MMC SD from eMMC, loop and RAM,
 * refuses ambiguous devices, and never formats a card. */
static inline bool diamond_camera_sd(const char *root,uid_t user)
{
    char target[PATH_MAX], scratch[PATH_MAX];
    unsetenv("DIAMOND_CAMERA_OUTPUT");
    if (snprintf(target,sizeof target,"%s/tmp/diamond-camera",root)>=(int)sizeof target ||
        snprintf(scratch,sizeof scratch,"%s/tmp/diamond-camera-sd",root)>=(int)sizeof scratch) return false;
    return !diamond_bind_sd_environment(target,scratch,user,"Camera");
}
#endif
