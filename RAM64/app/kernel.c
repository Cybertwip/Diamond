// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Hosted, memory-only worker. The board startup and USB drivers aren't linked.
#include "worker.h"
static struct worker host;
unsigned char *mailbox(void) { return (unsigned char *)&host.frame; }
float *pool(void) { return host.ram; }
void init(void) { configure(&host, NULL); }
int calculate(unsigned op, unsigned rows, unsigned n, unsigned k) {
    host.frame.h = (struct header){.op=op, .m=rows, .n=n, .k=k,
                                   .b=DIM*DIM, .out=2*DIM*DIM};
    return compute_job(&host);
}
unsigned exchange(unsigned bytes) {
    struct header *h = &host.frame.h;
    if (bytes < sizeof *h || bytes > sizeof host.frame || h->count > CHUNK ||
        bytes != sizeof *h + 4*h->count || h->op > GELU)
        return 0;
    execute(&host);
    return sizeof *h + 4*h->count;
}
