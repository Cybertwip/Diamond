// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Hosted, memory-only worker. The board startup and USB drivers aren't linked.
#include "worker.h"
static struct worker host;
float *pool(void) { return host.ram; }
void init(void) { configure(&host, NULL); }
int calculate(unsigned op, unsigned rows, unsigned n, unsigned k) {
    host.frame.h = (struct header){.op=op, .m=rows, .n=n, .k=k,
                                   .b=DIM*DIM, .out=2*DIM*DIM};
    return compute_job(&host);
}
