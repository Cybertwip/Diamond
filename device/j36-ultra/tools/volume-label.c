/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#include <stdio.h>
#include <stddef.h>

/* The armhf runtime ships libblkid.so.1 alongside mke2fs. */
typedef struct blkid_struct_probe *blkid_probe;
extern blkid_probe blkid_new_probe_from_filename(const char *);
extern int blkid_do_safeprobe(blkid_probe);
extern int blkid_probe_lookup_value(blkid_probe,const char *,const char **,size_t *);
extern void blkid_free_probe(blkid_probe);

int main(int argc, char **argv)
{
    if (argc != 2) return 1;
    blkid_probe probe = blkid_new_probe_from_filename(argv[1]);
    if (!probe) return 1;
    const char *label;
    size_t len;
    int ok = blkid_do_safeprobe(probe) == 0 &&
        blkid_probe_lookup_value(probe, "LABEL", &label, &len) == 0;
    if (ok) {
        if (len && label[len-1] == 0) --len;
        ok = len && fwrite(label, 1, len, stdout) == len;
    }
    blkid_free_probe(probe);
    return !ok;
}
