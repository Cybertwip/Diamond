#include <assert.h>
#include "../firmware/panel/discovery.c"
int main(void) {
    // A compressed PTR, SRV and A answer from a RAM64 service.
    uint8_t p[] =
        "\x00\x00\x84\x00\x00\x00\x00\x01\x00\x00\x00\x02"
        SERVICE "\0\0\014\0\1\0\0\0\074\0\7"
        "\4Node\xc0\014"
        "\xc0\057\0\041\0\1\0\0\0\074\0\015"
        "\0\0\0\0\x12\x34\4Host\xc0\036"
        "\xc0\110\0\1\0\1\0\0\0\074\0\4\xc0\xa8\1\2";
    uint8_t source[]={192,168,1,2};
    unsigned n=sizeof(p)-1;
    assert(service_port(p,n,source)==0x1234);
    for (unsigned i=0;i<n;i++) assert(!service_port(p,i,source));
    source[3]=3;
    assert(!service_port(p,n,source));
    source[3]=2;
    p[13]='?';assert(!service_port(p,n,source));p[13]='_';
    p[47]=192;p[48]=47;assert(!service_port(p,n,source));
}
