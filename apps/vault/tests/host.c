// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// A libfido2 client with a local, packet-oriented test transport. Never
// enumerates hardware or contacts any external site.
#include <fido.h>
#include <fido/es256.h>
#include <poll.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

static void *start(const char *unused) { (void)unused; return stdin; }
static void finish(void *unused) { (void)unused; }
static int receive(void *unused, unsigned char *buf, size_t len, int ms) {
    (void)unused;
    struct pollfd fd = {0, POLLIN, 0};
    if (poll(&fd, 1, ms) <= 0) return -1;
    return (int)read(0, buf, len);
}
static int transmit(void *unused, const unsigned char *buf, size_t len) {
    (void)unused;
    if (len != 65 || buf[0] || write(1, buf + 1, 64) != 64) return -1;
    return 65;
}
#define OK(x) do {int r=(x); if (r != FIDO_OK) {fprintf(stderr, "%s failed (%s)\n", #x,fido_strerr(r));return 1;}} while (0)

int main(void) {
    fido_init(FIDO_DISABLE_U2F_FALLBACK);
    const fido_dev_io_t io = {start, finish, receive, transmit};
    fido_dev_t *dev = fido_dev_new();
    es256_pk_t *keys[2] = {es256_pk_new(), es256_pk_new()};
    unsigned char hash[32] = {1}, users[2][8] = {{2}, {4}}, salt[32] = {3};
    OK(fido_dev_set_io_functions(dev, &io));
    OK(fido_dev_set_timeout(dev, 8000));
    OK(fido_dev_open(dev, "local-test"));
    for (int i = 0; i < 2; ++i) {
        fido_cred_t *cred = fido_cred_new();
        hash[0]++;
        OK(fido_cred_set_type(cred, COSE_ES256));
        OK(fido_cred_set_rp(cred, "localhost", "Local test"));
        OK(fido_cred_set_user(cred, users[i], sizeof users[i], i ? "new" : "old", "Test", NULL));
        OK(fido_cred_set_clientdata_hash(cred, hash, sizeof hash));
        OK(fido_cred_set_rk(cred, FIDO_OPT_TRUE));
        OK(fido_cred_set_uv(cred, FIDO_OPT_TRUE));
        OK(fido_cred_set_extensions(cred, FIDO_EXT_HMAC_SECRET));
        OK(fido_dev_make_cred(dev, cred, NULL));
        OK(es256_pk_from_ptr(keys[i], fido_cred_pubkey_ptr(cred), fido_cred_pubkey_len(cred)));
        fido_cred_free(&cred);
    }
    for (int i = 0; i < 2; ++i) {
        fido_assert_t *a = fido_assert_new();
        hash[0]++;
        OK(fido_assert_set_clientdata_hash(a, hash, sizeof hash));
        OK(fido_assert_set_rp(a, "localhost"));
        OK(fido_assert_set_uv(a, FIDO_OPT_TRUE));
        OK(fido_assert_set_extensions(a, FIDO_EXT_HMAC_SECRET));
        OK(fido_assert_set_hmac_salt(a, salt, sizeof salt));
        OK(fido_dev_get_assert(dev, a, NULL));
        OK(fido_assert_verify(a, 0, COSE_ES256, keys[i]));
        if (fido_assert_count(a) != 1 || fido_assert_hmac_secret_len(a, 0) != 32 ||
            fido_assert_user_id_len(a, 0) != sizeof users[i] ||
            memcmp(fido_assert_user_id_ptr(a, 0), users[i], sizeof users[i])) return 2;
        fido_assert_free(&a);
        es256_pk_free(&keys[i]);
    }
    OK(fido_dev_close(dev));
    fido_dev_free(&dev);
    return 0;
}
