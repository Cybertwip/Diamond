/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* Reference output for the 32#_GSV1201S_3in1_PD_V1.6 dock. The machine
 * running this program supplies native DP Alt Mode on its display port.
 * DVF1 comes over USB data (possibly through the dock's USB-A port)
 * or a recorded file. Only the host feeds the dock's DP lanes. */
#include "encode.h"
#include <SDL.h>
#include <errno.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static struct dv_receiver rx;
static int quit;

struct input {
    uint8_t buffer[16384];
    uint8_t *pattern;
    size_t pos, end;
    uint64_t bytes;
};

static void make_bars(struct input *in)
{
    const uint16_t colors[] = {0xffff, 0xffe0, 0x07ff, 0x07e0, 0xf81f, 0xf800, 0x001f, 0};
    for (unsigned i = 0; i < DV_PIXELS; ++i)
        rx.pixels[i] = colors[(i % DV_WIDTH) / (DV_WIDTH / 8)];
    in->end = dv_encode(in->pattern, 0, rx.pixels, NULL);
    memset(rx.pixels, 0, sizeof rx.pixels);
}

static int closing(void)
{
    SDL_Event e;
    while (SDL_PollEvent(&e)) {
        if (e.type == SDL_QUIT || (e.type == SDL_KEYDOWN && e.key.keysym.sym == SDLK_ESCAPE))
            return 1;
    }
    return 0;
}

/* Keep the display responsive while the sender suppresses static frames. */
static int input_read(void *ctx, uint8_t *dst, size_t capacity)
{
    struct input *in = ctx;
    while (in->pos == in->end) {
        if (in->pattern) return 0;
        if (closing()) {
            quit = 1;
            return -1;
        }
        struct pollfd p = { .fd = STDIN_FILENO, .events = POLLIN };
        int ready = poll(&p, 1, 50);
        if (!ready || (ready < 0 && errno == EINTR)) continue;
        if (ready < 0) return -1;
        ssize_t n = read(p.fd, in->buffer, sizeof in->buffer);
        if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (n <= 0) return (int)n;
        in->end = (size_t)n;
        in->pos = 0;
    }
    size_t n = in->end - in->pos;
    if (n > capacity) n = capacity;
    memcpy(dst, (in->pattern ? in->pattern : in->buffer) + in->pos, n);
    in->pos += n;
    in->bytes += n;
    return (int)n;
}

static int run(int display, int fullscreen, int bars)
{
    int location = SDL_WINDOWPOS_CENTERED_DISPLAY(display);
    SDL_Window *window = SDL_CreateWindow("Diamond USB video", location, location,
        DV_WIDTH, DV_HEIGHT, fullscreen ? SDL_WINDOW_FULLSCREEN_DESKTOP : SDL_WINDOW_RESIZABLE);
    SDL_Renderer *renderer = window ? SDL_CreateRenderer(window, -1, 0) : NULL;
    SDL_Texture *texture = renderer ? SDL_CreateTexture(renderer, SDL_PIXELFORMAT_RGB565,
        SDL_TEXTUREACCESS_STREAMING, DV_WIDTH, DV_HEIGHT) : NULL;
    int rc = 1;
    struct input in = {0};
    unsigned frames = 0;
    unsigned previous_frames = 0;
    uint64_t previous_bytes = 0;
    Uint32 previous_ticks = 0;
    if (!texture || SDL_RenderSetLogicalSize(renderer, DV_WIDTH, DV_HEIGHT)) goto failure;
    if (bars) {
        in.pattern = malloc(DV_MAX_PACKET);
        if (!in.pattern) {
            fprintf(stderr, "Cannot allocate test pattern\n");
            goto done;
        }
        make_bars(&in);
    }
    for (;;) {
        int result = dv_receive(&rx, input_read, &in);
        if (result != DV_FRAME) {
            if (quit || (result == DV_END && frames)) rc = 0;
            else fprintf(stderr, "DVF1 input failed after %u frames (status %d)\n", frames, result);
            break;
        }
        if (SDL_UpdateTexture(texture, NULL, rx.pixels, DV_WIDTH * 2) ||
            SDL_RenderClear(renderer) || SDL_RenderCopy(renderer, texture, NULL, NULL))
            goto failure;
        SDL_RenderPresent(renderer);
        ++frames;
        /* Count only completed frame changes. Static screens have no DVF1
         * payload, and the monitor refresh rate is independent of the USB link. */
        Uint32 now = SDL_GetTicks();
        Uint32 elapsed = now - previous_ticks;
        if (frames == 1 || elapsed >= 2000) {
            if (frames > 1)
                fprintf(stderr, "%.1f updates/s  %.2f MiB/s DVF1\n",
                        (frames - previous_frames) * 1000.0 / elapsed,
                        (in.bytes - previous_bytes) * 1000.0 / (elapsed * 1048576.0));
            previous_frames = frames;
            previous_bytes = in.bytes;
            previous_ticks = now;
        }
        if (bars) {
            Uint32 start = SDL_GetTicks();
            while (SDL_GetTicks() - start < 5000 && !closing()) {
                SDL_Delay(50);
                if (SDL_RenderClear(renderer) || SDL_RenderCopy(renderer, texture, NULL, NULL))
                    goto failure;
                SDL_RenderPresent(renderer);
            }
            rc = 0;
            break;
        }
    }
    fprintf(stderr, "%u DVF1 frames displayed\n", frames);
    goto done;
failure:
    fprintf(stderr, "Display error: %s\n", SDL_GetError());
done:
    free(in.pattern);
    if (texture) SDL_DestroyTexture(texture);
    if (renderer) SDL_DestroyRenderer(renderer);
    if (window) SDL_DestroyWindow(window);
    return rc;
}

int main(int argc, char **argv)
{
    int list = argc == 2 && !strcmp(argv[1], "--list");
    int bars = argc > 1 && !strcmp(argv[1], "--bars");
    int opt = 1 + bars;
    int fullscreen = argc == opt + 2 && !strcmp(argv[opt], "--display");
    if (argc != opt && !list && !fullscreen) {
        fprintf(stderr, "usage: %s --list | [--bars] [--display INDEX]\n", argv[0]);
        return 2;
    }
    if (SDL_Init(SDL_INIT_VIDEO)) {
        fprintf(stderr, "SDL: %s\n", SDL_GetError());
        return 1;
    }
    int count = SDL_GetNumVideoDisplays(), rc = 0;
    if (count <= 0) {
        fprintf(stderr, "No display available%s%s\n", count < 0 ? ": " : "", count < 0 ? SDL_GetError() : "");
        rc = 1;
    } else if (list) {
        for (int i = 0; i < count; ++i)
            printf("%d  %s\n", i, SDL_GetDisplayName(i));
    } else {
        char *end = NULL;
        long index = fullscreen ? strtol(argv[opt + 1], &end, 10) : 0;
        if ((fullscreen && (!*argv[opt + 1] || *end)) || index < 0 || index >= count) {
            fprintf(stderr, "Choose a connected display from --list\n");
            rc = 2;
        } else {
            rc = run((int)index, fullscreen, bars);
        }
    }
    SDL_Quit();
    return rc;
}
