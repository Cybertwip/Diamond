// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Outbound LAN worker. Only compute tiles and this session's cached operands
// are reachable here. Storage, physical addresses and USB frames stay private.
#include "panel.h"
#include "protocol.h"
#include "mt6592_wifi_crypto.h"

#define GREETING "Power Intelligence RAM64/1"
#define PROTOCOL "power-ram64.v1"
#define GUID "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

unsigned beacon(const char *data,unsigned length) {
    const unsigned offset=sizeof GREETING;
    if (length<offset+4 || length>offset+5 || memcmp(data,GREETING " ",offset)) return 0;
    unsigned port=0;
    for (unsigned i=offset;i<length;i++) {
        if (data[i]<'0' || data[i]>'9') return 0;
        port=port*10+data[i]-'0';
    }
    return port>=1024 && port<=65535 ? port : 0;
}
static void base64(const uint8_t *data,unsigned n,char *out) {
    static const char alphabet[]="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    for (unsigned i=0;i<n;i+=3) {
        unsigned v=(data[i]<<16) | (i+1<n ? data[i+1]<<8 : 0) | (i+2<n ? data[i+2] : 0);
        *out++=alphabet[v>>18]; *out++=alphabet[v>>12&63];
        *out++=i+1<n ? alphabet[v>>6&63] : '=';
        *out++=i+2<n ? alphabet[v&63] : '=';
    }
    *out=0;
}
static char *number(char *p,unsigned x) {
    if (x>9) p=number(p,x/10);
    *p++='0'+x%10;
    return p;
}
static char *append(char *p,const char *s) {
    size_t n=strlen(s);
    memcpy(p,s,n);
    return p+n;
}

static struct {
    char accept[29], http[1536];
    unsigned upgraded,greeted,used,header,kind,remaining,opcode,total,control_size;
    uint8_t h[4],control[125];
    union { uint8_t bytes[32792]; uint32_t words[8198]; float values[8198]; } tile;
} ws;
static union { uint8_t bytes[8+12+4096*4]; float values[5+4096]; } reply;

int ws_greeted(void) { return ws.greeted; }
int ws_begin(const char *address,unsigned port) {
    if (!host->cores || host->cores>8 || strlen(address)>15 || port>65535) return -1;
    memset(&ws,0,sizeof ws);
    uint32_t nonce[4];
    for (unsigned i=0;i<4;i++) nonce[i]=network_random();
    char key[25], challenge[24+sizeof GUID];
    uint8_t hash[20];
    base64((uint8_t *)nonce,16,key);
    append(append(challenge,key),GUID);
    mt6592_wifi_sha1((uint8_t *)challenge,sizeof challenge-1,hash);
    base64(hash,20,ws.accept);
    char *p=append(ws.http,"GET /ram64/v1?cpus=");
    p=number(p,host->cores);
    p=number(append(p,"&mib="),host->mib);
    // Describe the board without exposing addresses or adding LAN storage commands.
    p=number(append(p,"&board=j36-ultra&pool="),host->pool_bytes);
    if (host->hyper_words) p=number(append(p,"&hyper_words="),host->hyper_words);
    if (host->adaptive) {
        host->adaptive(host->worker,NULL,NULL,NULL);
        p=append(p,"&adaptive=1");
    }
    if (host->power_checks) p=append(p,"&power=1");
    p=append(p,"&scale=1");
    p=append(append(p," HTTP/1.1\r\nHost: "),address);
    *p++=':'; p=number(p,port);
    p=append(p,"\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
               "Sec-WebSocket-Protocol: " PROTOCOL "\r\nSec-WebSocket-Key: ");
    p=append(append(p,key),"\r\n\r\n");
    return network_send(ws.http,p-ws.http);
}
static int equal_lower(const char *s,const char *lower) {
    while (*s) {
        unsigned char c=*s++;
        if (c>='A' && c<='Z') c+=32;
        if (c!=*lower++) return 0;
    }
    return !*lower;
}
static int upgrade(void) {
    if (strncmp(ws.http,"HTTP/1.1 101 ",13)) return -1;
    unsigned fields=0;
    char *p=strstr(ws.http,"\r\n")+2;
    while (*p!='\r') {
        char *end=strstr(p,"\r\n");
        if (!end) return -1;
        *end=0;
        char *v=strchr(p,':');
        if (!v) return -1;
        *v++=0;
        while (*v==' ' || *v=='\t') v++;
        if (equal_lower(p,"sec-websocket-accept") && !strcmp(v,ws.accept)) fields|=1;
        if (equal_lower(p,"sec-websocket-protocol") && !strcmp(v,PROTOCOL)) fields|=2;
        if (equal_lower(p,"upgrade") && equal_lower(v,"websocket")) fields|=4;
        if (equal_lower(p,"connection") && equal_lower(v,"upgrade")) fields|=8;
        p=end+2;
    }
    ws.upgraded=fields==15;
    return ws.upgraded ? 0 : -1;
}
static int send_frame(unsigned op,const void *src,unsigned size) {
    unsigned head=size<126 ? 6 : 8;
    uint8_t *buf=reply.bytes+8-head;
    buf[0]=128|op; buf[1]=128|(size<126 ? size : 126);
    if (head==8) { buf[2]=size>>8; buf[3]=size; }
    uint32_t mask=network_random();
    memcpy(buf+head-4,&mask,4);
    const uint8_t *p=src;
    for (unsigned i=0;i<size;i++) buf[head+i]=p[i]^buf[head-4+(i&3)];
    return network_send(buf,head+size);
}
static int message(void) {
    if (ws.kind==1) {
        if (!ws.greeted && ws.total==sizeof GREETING-1 && !memcmp(ws.tile.bytes,GREETING,ws.total)) {
            ws.greeted=1;
            return send_frame(1,"RAM64/1",7);
        }
        if (ws.greeted && ws.total==4 && !memcmp(ws.tile.bytes,"ping",4)) return send_frame(1,"pong",4);
        if (ws.greeted && host->power_checks && ws.total==5 && !memcmp(ws.tile.bytes,"power",5)) {
            // JHP1, ten little-endian words. No worker memory or control commands.
            const uint32_t stats[]={0x3150484au,host->uptime_ms,host->input_mv,host->min_mv,
                host->weak_samples,host->adc_errors,host->power_checks,host->power_errors,
                host->no_input,host->hold_restores};
            return send_frame(2,stats,sizeof stats);
        }
        return -1;
    }
    uint32_t *h=ws.tile.words;
    if (!ws.greeted || !host->cores || ws.total<24 || !h[1]) return -1;
    int adaptive=h[0]==0x324c3652u && host->adaptive;
    int scale=h[0]==0x334c3652u;
    if (!adaptive && !scale && h[0]!=0x314c3652u) return -1;
    unsigned op=h[2],m=h[3],n=h[4],k=h[5];
    // R6L2 uses the upper halves of m,n for 1-based operand references.
    unsigned ra=adaptive ? m>>16 : 0, rb=adaptive ? n>>16 : 0;
    if (adaptive) { m&=65535; n&=65535; }
    if (!m || m>512 || !n || n>512 || k>512 || op<4 || op>6 || (op==4)!=(k!=0)) return -1;
    unsigned a=k ? m*k : m*n, b=k ? k*n : m*n;
    // R6L3 carries one FP32 scale per 16-value row. Expand backwards
    // inside the existing tile, leaving adaptive session slots untouched.
    if (scale) {
        if (op!=6 || n!=16 || a>4096 || ws.total!=24+4*(a+m)) return -1;
        uint32_t *right=h+6+a;
        for (unsigned i=m;i--;) {
            uint32_t value=right[i];
            for (unsigned j=0;j<n;j++) right[i*n+j]=value;
        }
    }
    unsigned words=(ra ? 0 : a)+(rb ? 0 : b);
    if (a>4096 || b>4096 || m*n>4096 || m*n*k>131072 || (!scale && ws.total!=24+4*words)) return -1;
    for (unsigned i=6;i<6+words;i++) if ((h[i]&0x7f800000)==0x7f800000) return -1;
    memcpy(reply.bytes+8,h,8);
    if (adaptive) {
        uint32_t mask=host->adaptive(host->worker,h,ws.tile.values+6,reply.values+5);
        if (mask>7) return -1;
        memcpy(reply.bytes+16,&mask,4);
        return send_frame(2,reply.bytes+8,12+4*m*n);
    }
    host->compute(host->worker,op,m,n,k,ws.tile.values+6,ws.tile.values+6+a,reply.values+4);
    return send_frame(2,reply.bytes+8,8+4*m*n);
}
int ws_receive(const uint8_t *data,unsigned size) {
    while (size) {
        if (!ws.upgraded) {
            if (!*data || ws.used>=sizeof ws.http-1) return -1;
            ws.http[ws.used++]=*data++; size--;
            if (ws.used>=4 && !memcmp(ws.http+ws.used-4,"\r\n\r\n",4)) {
                ws.http[ws.used]=0;
                if (upgrade()) return -1;
            }
            continue;
        }
        if (!ws.remaining) {
            ws.h[ws.header++]=*data++; size--;
            if (ws.header<2) continue;
            if ((ws.h[0]&112) || ws.h[1]>=127) return -1;
            if (ws.h[1]==126 && ws.header<4) continue;
            ws.remaining=ws.header==4 ? ws.h[2]*256u+ws.h[3] : ws.h[1];
            ws.opcode=ws.h[0]&15;
            if (ws.opcode>=8) {
                if (!(ws.h[0]&128) || ws.remaining>125 || (ws.opcode!=9 && ws.opcode!=10)) return -1;
                ws.control_size=0;
            } else {
                if (ws.opcode>2 || (!!ws.opcode)==(!!ws.kind)) return -1;
                if (ws.opcode) ws.kind=ws.opcode;
                if (ws.remaining>sizeof ws.tile.bytes-ws.total) return -1;
            }
        }
        unsigned n=ws.remaining<size ? ws.remaining : size;
        if (ws.opcode>=8) {
            memcpy(ws.control+ws.control_size,data,n);
            ws.control_size+=n;
        } else {
            memcpy(ws.tile.bytes+ws.total,data,n);
            ws.total+=n;
        }
        ws.remaining-=n; data+=n; size-=n;
        if (ws.remaining) continue;
        ws.header=0;
        if (ws.opcode>=8) {
            if (ws.opcode==9 && send_frame(10,ws.control,ws.control_size)) return -1;
        } else if (ws.h[0]&128) {
            if (message()) return -1;
            ws.kind=ws.total=0;
        }
    }
    return 0;
}
