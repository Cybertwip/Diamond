// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#include <stdio.h>
#include <string.h>
#include <stddef.h>

/* Stable OpenSSL ABI; the target sysroot supplies libcrypto.so.3. */
extern int PKCS5_PBKDF2_HMAC_SHA1(const char *, int, const unsigned char *, int,
                                 int, int, unsigned char *);
extern void OPENSSL_cleanse(void *, size_t);

int main(void) {
    unsigned char lengths[2], password[63], ssid[32], key[32];
    if (fread(lengths, 1, 2, stdin) != 2 || lengths[0] < 8 || lengths[0] > sizeof(password) ||
        !lengths[1] || lengths[1] > sizeof(ssid)) return 1;
    int success = fread(password, 1, lengths[0], stdin) == lengths[0] &&
                  fread(ssid, 1, lengths[1], stdin) == lengths[1] &&
                  PKCS5_PBKDF2_HMAC_SHA1((const char *)password, lengths[0], ssid,
                                         lengths[1], 4096, sizeof(key), key);
    OPENSSL_cleanse(password, sizeof(password));
    if (success) {
        for (size_t i = 0; i < sizeof(key); ++i) printf("%02x", key[i]);
        putchar('\n');
    }
    OPENSSL_cleanse(key, sizeof(key));
    return success ? 0 : 1;
}
