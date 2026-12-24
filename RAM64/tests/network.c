#include <assert.h>
#include <stdio.h>
#include "protocol.c"
static struct controls control;
struct controls *host=&control;
static unsigned sent;
static uint8_t bytes[17000];
int network_send(const void *p,unsigned n) {
    assert(n<sizeof bytes);
    memcpy(bytes,p,n); bytes[n]=0; sent=n;
    return 0;
}
uint32_t network_random(void) { return 0; }
static void compute(void *cookie,unsigned op,unsigned m,unsigned n,unsigned k,
                    const float *left,const float *right,float *out) {
    if (op==6) {
        assert(!cookie && m==2 && n==16 && k==0);
        for (unsigned i=0;i<m*n;i++) {
            assert(right[i]==(i<16 ? 2.f : -3.f));
            out[i]=left[i]*right[i];
        }
        return;
    }
    assert(!cookie && op==4 && m==1 && n==1 && k==2);
    out[0]=left[0]*right[0]+left[1]*right[1];
}
static unsigned adaptive(void *cookie,const uint32_t *h,const float *data,float *out) {
    if (!h) return 0;
    assert(!cookie && h[2]==4 && h[3]==65537 && h[4]==1 && h[5]==2);
    assert(data[0]==3 && data[1]==4);
    *out=11;
    return 7;
}
static int receive(const void *p,unsigned n) {
    const uint8_t *s=p;
    for (unsigned i=0;i<n;i++) if (ws_receive(s+i,1)) return -1;
    return 0;
}
int main(void) {
    host->compute=compute; host->cores=8; host->mib=1011;
    assert(beacon(GREETING " 3456",sizeof GREETING+4)==3456);
    assert(!beacon(GREETING " 1023",sizeof GREETING+4));
    assert(!beacon(GREETING " 65536",sizeof GREETING+5));
    assert(!beacon(GREETING " 88xx",sizeof GREETING+4));
    host->pool_bytes=1061027840u;
    assert(!ws_begin("192.168.1.4",4567));
    assert(strstr((char *)bytes,"GET /ram64/v1?cpus=8&mib=1011&board=j36-ultra&pool=1061027840&scale=1 HTTP/1.1\r\n"));
    host->hyper_words=4231528448u;
    assert(!ws_begin("192.168.1.4",4567));
    assert(strstr((char *)bytes,"&pool=1061027840&hyper_words=4231528448&scale=1 HTTP/1.1\r\n"));
    host->adaptive=adaptive;
    assert(!ws_begin("192.168.1.4",4567));
    assert(strstr((char *)bytes,"&hyper_words=4231528448&adaptive=1&scale=1 HTTP/1.1\r\n"));
    host->power_checks=42;
    host->uptime_ms=917253;
    host->input_mv=4850;
    host->min_mv=4601;
    assert(!ws_begin("192.168.1.4",4567));
    assert(strstr((char *)bytes,"&adaptive=1&power=1&scale=1 HTTP/1.1\r\n"));
    assert(!strcmp(ws.accept,"ICX+Yqv66kxgM0FcWaLWlFLwTAI="));
    char response[]="HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                    "Sec-WebSocket-Accept: ICX+Yqv66kxgM0FcWaLWlFLwTAI=\r\n"
                    "Sec-WebSocket-Protocol: power-ram64.v1\r\n\r\n";
    assert(!receive(response,sizeof response-1));
    assert(!ws_greeted());
    assert(!receive("\x81\x1a" GREETING,sizeof GREETING+1));
    assert(ws_greeted() && sent==13 && !memcmp(bytes+6,"RAM64/1",7));
    uint32_t job[]={0x314c3652,9,4,1,1,2,0x3f800000,0x40000000,0x40400000,0x40800000};
    assert(!receive("\x02\x08",2) && !receive(job,8));
    assert(!receive("\x89\x02hi",4) && bytes[0]==0x8a);
    assert(!receive("\x80\x20",2) && !receive(job+2,32));
    float x; memcpy(&x,bytes+14,4);
    assert(sent==18 && bytes[0]==0x82 && !memcmp(bytes+6,job,8) && x==11);
    assert(!receive("\x81\x04ping",6) && !memcmp(bytes+6,"pong",4));
    assert(!receive("\x81\x05power",7));
    const uint32_t stats[]={0x3150484a,917253,4850,4601,0,0,42,0,0,0};
    assert(sent==46 && bytes[0]==0x82 && !memcmp(bytes+6,stats,sizeof stats));
    uint32_t scale[40]={0x334c3652,11,6,2,16,0};
    for (unsigned i=6;i<38;i++) scale[i]=0x3f800000;
    scale[38]=0x40000000; scale[39]=0xc0400000;
    assert(!receive("\x82\x7e\x00\xa0",4) && !receive(scale,sizeof scale));
    assert(sent==144 && !memcmp(bytes+8,scale,8));
    for (unsigned i=0;i<32;i++) {
        memcpy(&x,bytes+16+i*4,4);
        assert(x==(i<16 ? 2.f : -3.f));
    }
    ws.kind=2;
    memcpy(ws.tile.bytes,scale,sizeof scale);
    ws.total=sizeof scale-4;
    assert(message()<0);
    ws.total=sizeof scale;
    ws.tile.words[39]=0x7f800000;
    assert(message()<0);
    ws.kind=ws.total=0;
    uint32_t cached[]={0x324c3652,10,4,65537,1,2,0x40400000,0x40800000};
    assert(!receive("\x82\x20",2) && !receive(cached,sizeof cached));
    memcpy(&x,bytes+18,4);
    assert(sent==22 && !memcmp(bytes+6,cached,8) && bytes[14]==7 && x==11);
    // A rejected frame closes the connection. Exercise the validator
    // separately so the final malformed shape still reaches the parser.
    ws.total=24;
    assert(message()<0);
    host->adaptive=NULL;
    ws.total=sizeof cached;
    assert(message()<0);
    ws.total=0;
    job[3]=513;
    assert(!receive("\x82\x28",2) && receive(job,sizeof job)<0);
    assert(!ws_begin("10.0.0.1",4567));
    response[9]='3';
    assert(receive(response,sizeof response-1)<0);
}
