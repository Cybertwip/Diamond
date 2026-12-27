/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
/* One authenticated pull, one reply. Capture and the potentially blocking
 * write run away from the controller reader. Never queue frames behind a slow
 * host, and always join the writer before reusing the fd or the capture. */
#ifndef DIAMOND_STREAM_OUTPUT_H
#define DIAMOND_STREAM_OUTPUT_H
#include <pthread.h>

struct stream_output_worker {
    pthread_t thread;
    pthread_mutex_t lock;
    pthread_cond_t changed;
    struct dv_capture *capture;
    int fd, pending, stopped, error;
    int (*send)(int fd, uint8_t *packet, size_t length);
};

static void *stream_output_loop(void *opaque)
{
    struct stream_output_worker *w = opaque;
    pthread_mutex_lock(&w->lock);
    for (;;) {
        while (!w->pending && !w->stopped) pthread_cond_wait(&w->changed, &w->lock);
        if (!w->pending) break;
        pthread_mutex_unlock(&w->lock);
        uint8_t *data;
        size_t bytes = dv_capture_pull(w->capture, 1, &data);
        int error = w->send(w->fd, data, bytes);
        pthread_mutex_lock(&w->lock);
        w->error = error;
        w->pending = 0;
        pthread_cond_signal(&w->changed);
        if (error) break;
    }
    pthread_mutex_unlock(&w->lock);
    return NULL;
}

static int stream_request(struct stream_output_worker *w, struct dv_capture *capture,
                          int fd, int (*send)(int, uint8_t *, size_t))
{
    if (!w->capture) {
        w->fd = fd;
        w->send = send;
        w->pending = w->stopped = w->error = 0;
        if (pthread_mutex_init(&w->lock, NULL)) return -1;
        if (pthread_cond_init(&w->changed, NULL)) {
            pthread_mutex_destroy(&w->lock);
            return -1;
        }
        if (pthread_create(&w->thread, NULL, stream_output_loop, w)) {
            pthread_cond_destroy(&w->changed);
            pthread_mutex_destroy(&w->lock);
            return -1;
        }
        w->capture = capture;
    }
    pthread_mutex_lock(&w->lock);
    while (w->pending) pthread_cond_wait(&w->changed, &w->lock);
    int error = w->error;
    if (!error) {
        w->pending = 1;
        pthread_cond_signal(&w->changed);
    }
    pthread_mutex_unlock(&w->lock);
    return error;
}

static int stream_drain(struct stream_output_worker *w)
{
    if (!w->capture) return 0;
    pthread_mutex_lock(&w->lock);
    w->stopped = 1;
    pthread_cond_signal(&w->changed);
    pthread_mutex_unlock(&w->lock);
    pthread_join(w->thread, NULL);
    pthread_cond_destroy(&w->changed);
    pthread_mutex_destroy(&w->lock);
    w->capture = NULL;
    return w->error;
}
#endif
