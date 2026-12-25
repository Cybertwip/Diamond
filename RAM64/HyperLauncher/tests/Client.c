#include "hyperram.h"
#include <stdio.h>
#include <assert.h>
int main(int argc,char **argv) {
    static unsigned char src[HR_BLOCK_BYTES],dst[HR_BLOCK_BYTES];
    hr_session s;
    assert(argc==2 && !strcmp(argv[1],"two words"));
    assert(hr_open(&s));
    assert(s.capacity==strtoull(getenv("HYPERRAM_BYTES"),NULL,10));
    assert(s.capacity==16*strtoull(getenv("HYPERRAM_PHYSICAL_BYTES"),NULL,10));
    uint32_t last=(uint32_t)(s.capacity/HR_BLOCK_BYTES-1);
    for (size_t i=0;i<sizeof(src);i++) src[i]=(unsigned char)(i*31+7);
    assert(hr_put(&s,last,src));
    assert(!hr_put(&s,last+1,src));
    assert(hr_read(&s,last,dst) && !memcmp(src,dst,sizeof(src)));
    assert(hr_trim(&s,last) && hr_read(&s,last,dst));
    for (size_t i=0;i<sizeof(dst);i++) assert(!dst[i]);
    assert(s.capacity==strtoull(getenv("HYPER64_BYTES"),NULL,10));
    assert(hyper64_put(&s,H64_CPU64,last,src));
    assert(!hyper64_put(&s,H64_VRAM64,last+1,src));
    assert(hyper64_read(&s,H64_VRAM64,last,dst));
    for (size_t i=0;i<sizeof(dst);i++) assert(!dst[i]);
    assert(hyper64_put(&s,H64_VRAM64,last,dst));
    assert(hyper64_read(&s,H64_CPU64,last,dst) && !memcmp(src,dst,sizeof(src)));
    assert(hyper64_trim(&s,H64_CPU64,last));
    assert(hyper64_trim(&s,H64_VRAM64,last));
    hr_close(&s);
    puts("Native client passed");
}
