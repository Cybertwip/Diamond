// SPDX-License-Identifier: GPL-3.0-only
/* The test itself is a host binary. Use the guest prototypes at each ABI boundary. */
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "../libc/arm-pcs.h"

extern int bionic_sigfillset(unsigned long *);
extern int bionic_sigemptyset(unsigned long *);
extern int bionic_sigaddset(unsigned long *, int);
extern int bionic_sigdelset(unsigned long *, int);
extern int bionic_sigismember(const unsigned long *, int);
extern int bionic_sigprocmask(int, const unsigned long *, unsigned long *);
extern int bionic_pthread_sigmask(int, const unsigned long *, unsigned long *);
extern int bionic_sigpending(unsigned long *);
struct guest_action {
	void (*handler)(int);
	unsigned long mask;
	int flags;
	void (*restorer)(void);
};
extern int bionic_sigaction(int, const struct guest_action *, struct guest_action *);

static void check_signals(void)
{
	struct {
		unsigned long mask;
		unsigned char guard[128];
	} guest = {0};
	memset(guest.guard, 0x5a, sizeof guest.guard);
	assert(bionic_sigfillset(&guest.mask) == 0 && guest.mask == ~0UL);
	assert(bionic_sigdelset(&guest.mask, SIGUSR1) == 0);
	assert(!bionic_sigismember(&guest.mask, SIGUSR1));
	assert(bionic_sigemptyset(&guest.mask) == 0 && guest.mask == 0);
	assert(bionic_sigaddset(&guest.mask, SIGUSR1) == 0);
	assert(bionic_sigaddset(&guest.mask, 33) == -1 && errno == EINVAL);
	assert(bionic_sigismember(&guest.mask, SIGUSR1) == 1);
	struct guest_action act = {.handler = SIG_IGN, .mask = guest.mask}, saved, current;
	assert(bionic_sigaction(SIGUSR2, &act, &saved) == 0);
	assert(bionic_sigaction(SIGUSR2, NULL, &current) == 0);
	assert(current.handler == SIG_IGN && current.mask == guest.mask);
	assert(bionic_sigaction(SIGUSR2, &saved, NULL) == 0);
	unsigned long previous;
	assert(bionic_sigprocmask(SIG_BLOCK, &guest.mask, &previous) == 0);
	assert(bionic_pthread_sigmask(SIG_BLOCK, NULL, &guest.mask) == 0);
	assert(bionic_sigismember(&guest.mask, SIGUSR1) == 1);
	assert(bionic_sigpending(&guest.mask) == 0);
	assert(bionic_pthread_sigmask(SIG_SETMASK, &previous, NULL) == 0);
	for (size_t i = 0; i < sizeof guest.guard; i++)
		assert(guest.guard[i] == 0x5a);
}

extern FILE *bionic_fopen(char *, const char *);
extern FILE *bionic_fdopen(int, const char *);
extern FILE *bionic_freopen(const char *, const char *, FILE *);
extern int bionic_fflush(FILE *);
extern int bionic_fileno(FILE *);
extern int bionic_fgetpos(FILE *, int32_t *);
extern int bionic_fsetpos(FILE *, const int32_t *);
extern int bionic_fclose(FILE *);
extern size_t bionic_fwrite(const void *, size_t, size_t, FILE *);
extern size_t bionic___fread_chk(void *, size_t, size_t, FILE *, size_t);

static int inline_fileno(FILE *stream)
{
	// Pre-M NDK headers read __sFILE._file directly.
	int16_t fd;
	memcpy(&fd, (unsigned char *)stream + 14, sizeof(fd));
	return fd;
}

static void check_files(void)
{
	char path[] = "/tmp/atl-file-XXXXXX";
	int fd = mkstemp(path);
	assert(fd >= 0);
	FILE *fp = bionic_fdopen(fd, "w+");
	assert(fp && inline_fileno(fp) == fd && bionic_fileno(fp) == fd);
	struct { int32_t offset, guard[3]; } pos = {-1, {11, 22, 33}};
	assert(bionic_fgetpos(fp, &pos.offset) == 0 && pos.offset == 0);
	assert(pos.guard[0] == 11 && pos.guard[1] == 22 && pos.guard[2] == 33);
	assert(bionic_fwrite("abc", 1, 3, fp) == 3);
	assert(bionic_fflush(fp) == 0 && fsync(inline_fileno(fp)) == 0);
	assert(bionic_fsetpos(fp, &pos.offset) == 0);
	char buf[4] = {0};
	assert(bionic___fread_chk(buf, 1, 3, fp, sizeof buf) == 3 && !strcmp(buf, "abc"));
	assert(bionic_freopen(path, "r", fp) == fp);
	assert(inline_fileno(fp) == bionic_fileno(fp));
	assert(bionic_fclose(fp) == 0);
	fp = bionic_fopen(path, "r");
	assert(fp && inline_fileno(fp) == bionic_fileno(fp));
	assert(bionic_fclose(fp) == 0);
	assert(unlink(path) == 0);
	assert(bionic_fopen(path, "r") == NULL);
}

extern BIONIC_PCS double bionic_modf(double, double *);
extern BIONIC_PCS float bionic_modff(float, float *);
extern BIONIC_PCS double bionic_frexp(double, int *);
extern BIONIC_PCS double bionic_ldexp(double, int);
extern BIONIC_PCS double bionic_pow(double, double);
extern BIONIC_PCS double bionic_strtod(const char *, char **);

static void check_math(void)
{
	double whole;
	float integral;
	int exponent;
	char *tail;
	assert(bionic_modf(-2.25, &whole) == -0.25 && whole == -2.0);
	assert(bionic_modff(3.5f, &integral) == .5f && integral == 3.0f);
	assert(bionic_frexp(12, &exponent) == .75 && exponent == 4);
	assert(bionic_ldexp(.75, exponent) == 12);
	assert(bionic_pow(2, 3) == 8);
	assert(bionic_strtod("2.25s", &tail) == 2.25 && !strcmp(tail, "s"));
}

int main(void)
{
	check_signals();
	check_files();
	check_math();
	puts("ARM libc tests passed");
	return 0;
}
