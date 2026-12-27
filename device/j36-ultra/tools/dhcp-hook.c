// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <unistd.h>

#ifndef DIAMOND_DHCP_ROOT
#define DIAMOND_DHCP_ROOT ""
#endif
#define RUN DIAMOND_DHCP_ROOT "/run/diamond-wifi/"
#define RESOLVER DIAMOND_DHCP_ROOT "/etc/resolv.conf"
#define TEMP DIAMOND_DHCP_ROOT "/etc/.resolv.conf.new"

/* The app runner watches atomic resolver replacements. Keep DNS scoped to
 * the DHCP client that supplied it, with wired first in route-metric order. */
static int refresh_resolver(void) {
    const char *sources[] = {RUN "eth0.dns", RUN "wlan0.dns"};
    for (unsigned i = 0; i < 2; ++i) {
        FILE *in = fopen(sources[i], "r");
        if (!in) {
            if (errno != ENOENT) return 1;
            continue;
        }
        char buf[128];
        size_t n = fread(buf, 1, sizeof buf, in);
        int error = ferror(in);
        if (fclose(in) || error) return 1;
        if (!n) continue;
        FILE *out = fopen(TEMP, "w");
        if (!out) return 1;
        size_t written = fwrite(buf, 1, n, out);
        if (fclose(out) || written != n) return 1;
        return rename(TEMP, RESOLVER) != 0;
    }
    return unlink(RESOLVER) != 0 && errno != ENOENT;
}

int main(void) {
    const char *interface = getenv("interface"), *reason = getenv("reason");
    if (!interface || !reason) return 0;
    int wired = !strcmp(interface, "eth0");
    if (!wired && strcmp(interface, "wlan0")) return 0;
    const char *lease = wired ? RUN "ethernet" : RUN "lease";
    const char *dns = wired ? RUN "eth0.dns" : RUN "wlan0.dns";
    int lock = open(RUN "dhcp.lock", O_CREAT | O_RDWR | O_CLOEXEC, 0600);
    if (lock < 0 || flock(lock, LOCK_EX)) return 1;
    if (!strcmp(reason, "BOUND") || !strcmp(reason, "RENEW") ||
        !strcmp(reason, "REBIND") || !strcmp(reason, "REBOOT") || !strcmp(reason, "INFORM")) {
        const char *ip_address = getenv("new_ip_address");
        struct in_addr address;
        if (!ip_address || inet_pton(AF_INET, ip_address, &address) != 1) return 1;
        const char *servers = getenv("new_domain_name_servers");
        char *copy = strdup(servers ? servers : "");
        if (!copy) return 1;
        FILE *out = fopen(RUN ".dns.new", "w");
        if (!out) { free(copy); return 1; }
        char *save = NULL;
        unsigned count = 0;
        for (char *ip = strtok_r(copy, " \t", &save); ip && count < 3; ip = strtok_r(NULL, " \t", &save)) {
            if (inet_pton(AF_INET, ip, &address) == 1) {
                fprintf(out, "nameserver %s\n", ip);
                count++;
            }
        }
        free(copy);
        if (fclose(out) || rename(RUN ".dns.new", dns) || refresh_resolver()) return 1;
        out = fopen(RUN ".lease.new", "w");
        if (!out) return 1;
        fprintf(out, "%s\n", ip_address);
        if (fclose(out)) return 1;
        return rename(RUN ".lease.new", lease) != 0;
    }
    if (!strcmp(reason, "EXPIRE") || !strcmp(reason, "NAK") || !strcmp(reason, "STOP") ||
        !strcmp(reason, "NOCARRIER") || !strcmp(reason, "DEPARTED") ||
        !strcmp(reason, "RELEASE") || !strcmp(reason, "FAIL")) {
        unlink(lease);
        unlink(dns);
        return refresh_resolver();
    }
    return 0;
}
