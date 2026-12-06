/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* GUI fixture launched through the normal debug-app entry point. */
#include <SDL.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

static int inspect_nodes(void)
{
    DIR *dir = opendir("/dev/input");
    if (!dir) return -1;
    int count = 0;
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, "..")) continue;
        int fd = openat(dirfd(dir), entry->d_name, O_RDWR | O_NONBLOCK);
        if (fd >= 0 || errno != EACCES) return -1;
        fd = openat(dirfd(dir), entry->d_name, O_RDONLY | O_NONBLOCK);
        struct stat st;
        struct input_id id;
        if (fd < 0 || fstat(fd, &st) || !S_ISCHR(st.st_mode) ||
            (st.st_mode & 0777) != 0440 || st.st_uid != 0 || st.st_gid != getegid() ||
            ioctl(fd, EVIOCGID, &id) || id.vendor != 0x2454 || id.bustype != BUS_HOST)
            return -1;
        ++count;
        close(fd);
    }
    closedir(dir);
    return count;
}

int main(void)
{
    setvbuf(stdout, NULL, _IONBF, 0);
    if (getuid() != 65534 || inspect_nodes() != 1 || !access("/dev/uinput", F_OK)) return 1;
    SDL_SetHint(SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS, "1");
    if (SDL_Init(SDL_INIT_VIDEO | SDL_INIT_GAMECONTROLLER)) goto error;
    SDL_Window *window = SDL_CreateWindow("J36 gamepad test", 0, 0, 160, 120, SDL_WINDOW_SHOWN);
    if (!window || SDL_SetWindowInputFocus(window)) goto error;
    if (SDL_NumJoysticks() != 1) goto error;

    for (;;) {
        SDL_Event event;
        if (!SDL_WaitEventTimeout(&event, 100)) continue;
        if (event.type == SDL_CONTROLLERDEVICEADDED) {
            SDL_GameController *pad = SDL_GameControllerOpen(event.cdevice.which);
            if (!pad) goto error;
            printf("pad added %04x\n", SDL_GameControllerGetVendor(pad));
        } else if (event.type == SDL_CONTROLLERDEVICEREMOVED) {
            SDL_GameController *pad = SDL_GameControllerFromInstanceID(event.cdevice.which);
            if (!pad) goto error;
            printf("pad removed %04x\n", SDL_GameControllerGetVendor(pad));
            SDL_GameControllerClose(pad);
        } else if (event.type == SDL_CONTROLLERBUTTONDOWN || event.type == SDL_CONTROLLERBUTTONUP) {
            SDL_GameController *pad = SDL_GameControllerFromInstanceID(event.cbutton.which);
            printf("pad %04x %s %u\n", SDL_GameControllerGetVendor(pad),
                   SDL_GameControllerGetStringForButton(event.cbutton.button), event.cbutton.state);
            if (SDL_GameControllerGetButton(pad, SDL_CONTROLLER_BUTTON_BACK) &&
                SDL_GameControllerGetButton(pad, SDL_CONTROLLER_BUTTON_START)) break;
        } else if (event.type == SDL_CONTROLLERAXISMOTION) {
            SDL_GameController *pad = SDL_GameControllerFromInstanceID(event.caxis.which);
            printf("pad %04x %s %d\n", SDL_GameControllerGetVendor(pad),
                   SDL_GameControllerGetStringForAxis(event.caxis.axis), event.caxis.value);
        } else if (event.type == SDL_KEYDOWN || event.type == SDL_KEYUP) {
            printf("key %s %u\n", SDL_GetScancodeName(event.key.keysym.scancode), event.key.state);
        } else if (event.type == SDL_MOUSEBUTTONDOWN || event.type == SDL_MOUSEBUTTONUP) {
            fprintf(stderr, "Unexpected X11 input event %u\n", event.type);
            return 1;
        }
    }
    SDL_Quit();
    return 0;
error:
    fprintf(stderr, "SDL gamepad test: %s (%d joysticks)\n", SDL_GetError(), SDL_NumJoysticks());
    return 1;
}
