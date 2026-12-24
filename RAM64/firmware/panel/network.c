// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include "panel.h"
#include "protocol.h"
#include "discovery.h"
#include "lwip/init.h"
#include "lwip/dhcp.h"
#include "lwip/prot/dhcp.h"
#include "lwip/etharp.h"
#include "lwip/tcp.h"
#include "lwip/udp.h"
#include "lwip/timeouts.h"
#include "netif/ethernet.h"

static struct netif nic;
static struct tcp_pcb *peer;
static struct udp_pcb *discovery;
static uint32_t activity, last_query;
static uint32_t lease_started;
static unsigned lease_attempt;
enum { LEASE_WAIT_MS=20000, LEASE_ATTEMPTS=3 };
static int queried;
static int initialized, active;
static uint8_t rx[1536], tx[1536];

uint32_t sys_now(void) { return ticks_ms(); }
uint64_t mt6592_timer_microseconds(void);
uint32_t network_random(void) {
    static uint32_t state;
    state^=(uint32_t)mt6592_timer_microseconds();
    state^=state<<13; state^=state>>17; state^=state<<5;
    return state;
}
static err_t transmit(struct netif *net,struct pbuf *p) {
    (void)net;
    if (p->tot_len>sizeof tx || pbuf_copy_partial(p,tx,p->tot_len,0)!=p->tot_len) return ERR_BUF;
    return mt6592_wifi_hif_net_send(tx,p->tot_len)<0 ? ERR_IF : ERR_OK;
}
static err_t setup(struct netif *net) {
    net->name[0]='w'; net->name[1]='l';
    net->hostname="ram64";
    net->mtu=1500; net->hwaddr_len=6;
    mt6592_wifi_hif_get_mac(net->hwaddr);
    net->output=etharp_output; net->linkoutput=transmit;
    net->flags=NETIF_FLAG_BROADCAST|NETIF_FLAG_ETHARP|NETIF_FLAG_ETHERNET;
    return ERR_OK;
}
static void error(void *arg,err_t code) { (void)arg; (void)code; peer=NULL; }
static err_t drop(void) {
    if (peer) tcp_abort(peer);
    peer=NULL;
    return ERR_ABRT;
}
int network_send(const void *bytes,unsigned length) {
    return !peer || tcp_write(peer,bytes,length,TCP_WRITE_FLAG_COPY)!=ERR_OK;
}
static err_t receive(void *arg,struct tcp_pcb *pcb,struct pbuf *p,err_t err) {
    (void)arg;
    if (!p) return drop();
    int bad=err!=ERR_OK;
    for (struct pbuf *q=p;q && !bad;q=q->next) bad=ws_receive(q->payload,q->len);
    if (!bad) tcp_recved(pcb,p->tot_len);
    pbuf_free(p);
    if (bad) return drop();
    activity=now_ms;
    tcp_output(pcb);
    return ERR_OK;
}
static err_t connected(void *arg,struct tcp_pcb *pcb,err_t err) {
    (void)arg;
    char address[16];
    if (err || !ip4addr_ntoa_r(&pcb->remote_ip,address,sizeof address) ||
        ws_begin(address,pcb->remote_port)) return drop();
    tcp_output(pcb);
    return ERR_OK;
}
static void announcement(void *arg,struct udp_pcb *pcb,struct pbuf *p,const ip_addr_t *addr,u16_t src) {
    (void)arg; (void)pcb;
    ip_addr_t ip=*addr;
    static uint8_t buf[1536];
    unsigned port=0;
    if (!peer && p->tot_len<=sizeof buf && pbuf_copy_partial(p,buf,p->tot_len,0)==p->tot_len) {
        port=beacon((const char *)buf,p->tot_len);
        if (!port && src==5353 && queried && now_ms-last_query<4000)
            port=service_port(buf,p->tot_len,(const uint8_t *)&ip.addr);
    }
    pbuf_free(p);
    unsigned a=ip4_addr1(&ip), b=ip4_addr2(&ip);
    if (!port || peer || !host->cores || !network_ready() ||
        !(a==10 || (a==172 && b>=16 && b<=31) || (a==192 && b==168)) ||
        !ip4_addr_netcmp(&ip,netif_ip4_addr(&nic),netif_ip4_netmask(&nic)) ||
        ip4_addr_eq(&ip,netif_ip4_addr(&nic)) || ip4_addr_isbroadcast(&ip,&nic)) return;
    peer=tcp_new();
    if (!peer) return;
    activity=now_ms;
    tcp_err(peer,error);
    tcp_recv(peer,receive);
    tcp_nagle_disable(peer);
    if (tcp_connect(peer,&ip,port,connected)!=ERR_OK) drop();
}
int network_ready(void) {
    return active && dhcp_supplied_address(&nic) && !ip4_addr_isany(netif_ip4_addr(&nic));
}
unsigned network_dhcp_attempt(void) { return lease_attempt; }
int network_dhcp_delayed(void) { return lease_attempt>1; }
static int lease_timed_out(void) {
    struct dhcp *client=netif_dhcp_data(&nic);
    // lwIP probes the offered address for conflicts before binding it.
    // An ACK near the deadline still gets a full probing interval.
    return now_ms-lease_started>=LEASE_WAIT_MS &&
           (!client || client->state!=DHCP_STATE_CHECKING);
}
int network_dhcp_expired(void) {
    return lease_attempt>=LEASE_ATTEMPTS && lease_timed_out();
}
static void start_lease(void) {
    if (netif_dhcp_data(&nic)) dhcp_release_and_stop(&nic);
    ++lease_attempt;
    lease_started=now_ms;
    // lwIP retransmits each exchange with backoff. On allocation or
    // transmission failure the same deadline also bounds startup.
    (void)dhcp_start(&nic);
}
int network_joined(void) {
    return peer && peer->state==ESTABLISHED && ws_greeted();
}
void network_poll(int enable) {
    if (!enable) {
        if (!active) return;
        drop();
        if (netif_dhcp_data(&nic)) dhcp_release_and_stop(&nic);
        netif_set_down(&nic);
        netif_set_link_down(&nic);
        netif_set_addr(&nic,IP4_ADDR_ANY,IP4_ADDR_ANY,IP4_ADDR_ANY);
        lease_attempt=active=queried=0;
        return;
    }
    if (!initialized) {
        lwip_init();
        if (!netif_add(&nic,NULL,NULL,NULL,NULL,setup,ethernet_input)) return;
        netif_set_default(&nic);
        initialized=1;
    }
    if (!active) {
        mt6592_wifi_hif_get_mac(nic.hwaddr);
        netif_set_link_up(&nic);
        netif_set_up(&nic);
        active=1;
        start_lease();
    }
    for (unsigned i=0;i<8;i++) {
        // A receive callback can compute a tile and synchronously drain a
        // whole TCP window. Keep CPU0's power service live between frames.
        if (host->service) host->service(host->worker);
        int size=mt6592_wifi_hif_net_poll_rx(rx,sizeof rx);
        if (size<=0) break;
        struct pbuf *p=pbuf_alloc(PBUF_RAW,size,PBUF_POOL);
        if (p && (pbuf_take(p,rx,size)!=ERR_OK || nic.input(p,&nic)!=ERR_OK)) pbuf_free(p);
    }
    sys_check_timeouts();
    if (!network_ready()) {
        if (!lease_attempt) {
            // The previous lease expired or was revoked. lwIP restarts
            // negotiation itself, so start a fresh deadline for it.
            drop();
            queried=0;
            lease_attempt=1;
            lease_started=now_ms;
        } else if (lease_attempt<LEASE_ATTEMPTS && lease_timed_out()) {
            start_lease();
        }
        return;
    }
    lease_attempt=0;
    // Reserve the DHCP socket before opening discovery. A failed discovery
    // allocation must leave DHCP, renewal and conflict detection running.
    if (!discovery) {
        discovery=udp_new();
        if (!discovery) return;
        if (udp_bind(discovery,IP_ADDR_ANY,47664)!=ERR_OK) {
            udp_remove(discovery); discovery=NULL; return;
        }
        udp_recv(discovery,announcement,NULL);
    }
    if (!peer && host->cores && (!queried || now_ms-last_query>=5000)) {
        ip_addr_t multicast;
        IP4_ADDR(&multicast,224,0,0,251);
        struct pbuf *p=pbuf_alloc(PBUF_TRANSPORT,sizeof service_query - 1,PBUF_RAM);
        if (p) {
            if (pbuf_take(p,service_query,sizeof service_query - 1)==ERR_OK)
                udp_sendto(discovery,p,&multicast,5353);
            pbuf_free(p);
        }
        queried=1;
        last_query=now_ms;
    }
    if (peer && now_ms-activity>(peer->state==ESTABLISHED ? 45000u : 5000u)) drop();
}
