// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include <arpa/inet.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(void) {
    const char *interface = getenv("interface"), *reason = getenv("reason");
    if (!interface || strcmp(interface, "wlan0") || !reason) return 0;
    if (!strcmp(reason, "BOUND") || !strcmp(reason, "RENEW") ||
        !strcmp(reason, "REBIND") || !strcmp(reason, "REBOOT") || !strcmp(reason, "INFORM")) {
        const char *ip_address = getenv("new_ip_address");
        struct in_addr address;
        if (!ip_address || inet_pton(AF_INET, ip_address, &address) != 1) return 1;
        const char *servers = getenv("new_domain_name_servers");
        char *copy = strdup(servers ? servers : "");
        if (!copy) return 1;
        FILE *out = fopen("/etc/.resolv.conf.new", "w");
        if (!out) { free(copy); return 1; }
        char *save = NULL;
        for (char *ip = strtok_r(copy, " \t", &save); ip; ip = strtok_r(NULL, " \t", &save)) {
            struct in_addr address;
            if (inet_pton(AF_INET, ip, &address) == 1) fprintf(out, "nameserver %s\n", ip);
        }
        free(copy);
        if (fclose(out) != 0 || rename("/etc/.resolv.conf.new", "/etc/resolv.conf") != 0) return 1;
        out = fopen("/run/diamond-wifi/.lease.new", "w");
        if (!out) return 1;
        fprintf(out, "%s\n", ip_address);
        if (fclose(out) != 0) return 1;
        return rename("/run/diamond-wifi/.lease.new", "/run/diamond-wifi/lease") != 0;
    }
    if (!strcmp(reason, "EXPIRE") || !strcmp(reason, "NAK") || !strcmp(reason, "STOP") ||
        !strcmp(reason, "NOCARRIER") || !strcmp(reason, "DEPARTED") ||
        !strcmp(reason, "RELEASE") || !strcmp(reason, "FAIL")) {
        unlink("/etc/resolv.conf");
        unlink("/run/diamond-wifi/lease");
    }
    return 0;
}
