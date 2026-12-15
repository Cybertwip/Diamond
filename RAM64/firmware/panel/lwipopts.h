#pragma once
#define NO_SYS 1
#define LWIP_NETCONN 0
#define LWIP_SOCKET 0
#define LWIP_DHCP 1
// The second exchange requests broadcast replies from routers that
// cannot deliver a unicast OFFER/ACK before an address is configured.
// Renewals and rebinding retain lwIP's normal ciaddr and flags.
unsigned network_dhcp_attempt(void);
#define LWIP_HOOK_DHCP_APPEND_OPTIONS(net, client, phase, msg, kind, len) do { \
    if (((phase)==DHCP_STATE_SELECTING || (phase)==DHCP_STATE_REQUESTING) && \
        network_dhcp_attempt()==2u) (msg)->flags=PP_HTONS(0x8000u); \
} while (0)
#define LWIP_DNS 0
#define LWIP_IPV6 0
#define LWIP_STATS 0
#define LWIP_NETIF_HOSTNAME 1
#define LWIP_NOASSERT 1
#define MEM_ALIGNMENT 4
#define MEM_SIZE (56*1024)
#define PBUF_POOL_SIZE 16
#define IP_REASSEMBLY 0
#define IP_FRAG 0
#define TCP_MSS 1460
#define TCP_WND (8*TCP_MSS)
#define TCP_SND_BUF (14*TCP_MSS)
#define TCP_SND_QUEUELEN 56
#define MEMP_NUM_TCP_SEG 64
#define LWIP_TCP_KEEPALIVE 1
#define LWIP_SINGLE_NETIF 1
#define SYS_LIGHTWEIGHT_PROT 0
