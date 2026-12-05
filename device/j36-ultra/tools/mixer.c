// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <sound/asound.h>

static int control(int fd, const char *name, long value)
{
    struct snd_ctl_elem_info info = {0};
    struct snd_ctl_elem_value elem = {0};
    info.id.iface = SNDRV_CTL_ELEM_IFACE_MIXER;
    snprintf((char *)info.id.name, sizeof(info.id.name), "%s", name);
    if (ioctl(fd, SNDRV_CTL_IOCTL_ELEM_INFO, &info) < 0)
        return -1;
    elem.id = info.id;
    for (unsigned i = 0; i < info.count && i < 128; ++i)
        elem.value.integer.value[i] = value;
    return ioctl(fd, SNDRV_CTL_IOCTL_ELEM_WRITE, &elem);
}

int main(int argc, char **argv)
{
    if (argc != 4) return 2;
    int volume = atoi(argv[1]), enabled = atoi(argv[2]), speaker = atoi(argv[3]);
    if (volume < 0 || volume > 6 || enabled < 0 || enabled > 1 || speaker < 0 || speaker > 1)
        return 2;
    for (int card = 0; card < 8; ++card) {
        char path[64];
        snprintf(path, sizeof(path), "/dev/snd/controlC%d", card);
        int fd = open(path, O_RDWR);
        if (fd < 0) continue;
        if (control(fd, "Master Playback Volume", volume) >= 0) {
            int result = control(fd, "Master Playback Switch", enabled);
            result |= control(fd, "Speaker Amp Switch", speaker);
            result |= control(fd, "Headphone Switch", !speaker);
            close(fd);
            return result < 0;
        }
        close(fd);
    }
    return 1;
}
