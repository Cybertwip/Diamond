// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// DNS-SD as used by RAM64 apps. Request a unicast reply (QU) so the
// station never needs promiscuous reception or a multicast receive filter.
#include "discovery.h"
#include <string.h>
#define SERVICE "\014_power-ram64\004_tcp\005local"
const uint8_t service_query[] =
    "\0\0\0\0\0\1\0\0\0\0\0\0" SERVICE "\0\0\014\200\1";
static unsigned u16(const uint8_t *p) { return (p[0]<<8)|p[1]; }

// Decompress a DNS name into wire labels (including final root). Pointers
// always refer back to earlier labels. Bound both output and work per name.
static unsigned unpack(const uint8_t *p,unsigned n,unsigned pos,uint8_t *out) {
    unsigned used=0,next=0;
    for (unsigned hops=0;pos<n && hops<48;hops++) {
        unsigned len=p[pos++];
        if ((len&192)==192) {
            if (pos>=n) return 0;
            unsigned target=((len&63)<<8)|p[pos++];
            if (target<12 || target>=pos-2) return 0;
            if (!next) next=pos;
            pos=target;
            continue;
        }
        if (len>63 || pos+len>n || used+1+len>255) return 0;
        out[used++]=len;
        if (!len) return next ? next : pos;
        while (len--) {
            uint8_t c=p[pos++];
            if (!c) return 0;
            out[used++]=c>='A' && c<='Z' ? c+32 : c;
        }
    }
    return 0;
}
static int same(const uint8_t *a,const uint8_t *b) {
    return !strcmp((const char *)a,(const char *)b);
}
unsigned service_port(const uint8_t *p,unsigned n,const uint8_t source[4]) {
    if (n<12 || n>1536 || (u16(p+2)&0xfa0f)!=0x8000 || u16(p+4)>1) return 0;
    unsigned count=u16(p+6)+u16(p+8)+u16(p+10),start=12;
    if (count<3 || count>32) return 0;
    uint8_t name[256],wanted[256]=SERVICE;
    if (u16(p+4)) {
        if (!(start=unpack(p,n,start,name)) || !same(name,wanted)) return 0;
        start+=4;
    }
    // Resolve PTR -> SRV -> A in any order, all from the same datagram.
    // Never use a third-party address supplied in a response.
    unsigned port=0;
    for (unsigned pass=0;pass<3;pass++) {
        unsigned pos=start,found=0;
        for (unsigned i=0;i<count;i++) {
            pos=unpack(p,n,pos,name);
            if (!pos || pos+10>n) return 0;
            unsigned type=u16(p+pos),length=u16(p+pos+8);
            int live=(u16(p+pos+2)&32767)==1 && (u16(p+pos+4)||u16(p+pos+6));
            pos+=10;
            if (pos+length>n) return 0;
            if (!found && live && same(name,wanted)) {
                if (!pass && type==12) {
                    if (unpack(p,n,pos,wanted)!=pos+length || !wanted[0] ||
                        !same(wanted+1+wanted[0],(const uint8_t *)SERVICE)) return 0;
                    found=1;
                } else if (pass==1 && type==33 && length>6) {
                    port=u16(p+pos+4);
                    if (port<1024 || unpack(p,n,pos+6,wanted)!=pos+length || !wanted[0]) return 0;
                    found=1;
                } else if (pass==2 && type==1 && length==4 && !memcmp(source,p+pos,4)) found=1;
            }
            pos+=length;
        }
        if (!found || pos!=n) return 0;
    }
    return port;
}
