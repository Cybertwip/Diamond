// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "worker.h"
#include "job.h"
#if BOARD == 1 && defined(USB_DEVICE)
_Static_assert(M*N + M*K + K*N <= CHUNK, "startup job exceeds initial cleared RAM");
#endif

// Boot without a host. Keep the result in the first words of solver scratch
// until the first client reuses it. Publish HELLO only after validation.
int startup_job(struct worker *w) {
    struct header *h = &w->frame.h;
    h->op = MATMUL;
    h->m = M;
    h->n = N;
    h->k = K;
    h->out = 0;
    h->a = M*N;
    h->b = h->a + M*K;
    for (unsigned i=0; i<M*K; ++i) w->ram[h->a+i] = left[i];
    for (unsigned i=0; i<K*N; ++i) w->ram[h->b+i] = right[i];
    if (compute_job(w) != OK) return -1;
    for (unsigned i=0; i<M*N; ++i)
        if (w->ram[i] != expected[i]) return -1;
    return 0;
}
