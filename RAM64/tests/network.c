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
    assert(!cookie && op==4 && m==1 && n==1 && k==2);
    out[0]=left[0]*right[0]+left[1]*right[1];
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
    assert(strstr((char *)bytes,"GET /ram64/v1?cpus=8&mib=1011&board=j36-ultra&pool=1061027840 HTTP/1.1\r\n"));
    host->hyper_words=4231528448u;
    assert(!ws_begin("192.168.1.4",4567));
    assert(strstr((char *)bytes,"&pool=1061027840&hyper_words=4231528448 HTTP/1.1\r\n"));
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
    job[3]=513;
    assert(!receive("\x82\x28",2) && receive(job,sizeof job)<0);
    assert(!ws_begin("10.0.0.1",4567));
    response[9]='3';
    assert(receive(response,sizeof response-1)<0);
}
