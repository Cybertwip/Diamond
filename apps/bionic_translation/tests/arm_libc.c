// SPDX-License-Identifier: GPL-3.0-only
/* The test itself is a host binary. Use the guest prototypes at each ABI boundary. */
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "../libc/arm-pcs.h"

extern int bionic_strerror_r(int, char *, size_t);
extern char *bionic___gnu_strerror_r(int, char *, size_t);

static void check_error_messages(void)
{
	char text[1024] = {0}, scratch[1024] = {0}, small[2] = {'x', 'y'};
	errno = EBUSY;
	assert(bionic_strerror_r(ENOENT, text, sizeof text) == 0);
	assert(text[0] && errno == EBUSY);
	assert(!strcmp(text, bionic___gnu_strerror_r(ENOENT, scratch, sizeof scratch)));
	assert(bionic_strerror_r(ENOENT, small, 1) == ERANGE);
	assert(small[0] == 0 && small[1] == 'y');
}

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
	errno = ENOENT;
	assert(bionic_pthread_sigmask(-1, &guest.mask, NULL) == EINVAL && errno == ENOENT);
	assert(bionic_sigprocmask(-1, &guest.mask, NULL) == -1 && errno == EINVAL);
	for (size_t i = 0; i < sizeof guest.guard; i++)
		assert(guest.guard[i] == 0x5a);
}

extern int bionic_sigsetjmp(void *, int) __attribute__((returns_twice));
extern int bionic__setjmp(void *) __attribute__((returns_twice));
extern void bionic_siglongjmp(void *, int) __attribute__((noreturn));
extern void bionic__longjmp(void *, int) __attribute__((noreturn));

static void check_jumps(void)
{
	struct { uint32_t first, buf[64], last[40]; } __attribute__((aligned(8))) env;
	memset(&env, 0xa5, sizeof env);
	sigset_t one, old, current;
	sigemptyset(&one);
	sigaddset(&one, SIGUSR1);
	assert(sigprocmask(SIG_BLOCK, &one, &old) == 0);
	int result = bionic_sigsetjmp(env.buf, 1);
	if (!result) {
		assert(sigprocmask(SIG_UNBLOCK, &one, NULL) == 0);
		bionic_siglongjmp(env.buf, 0);
	}
	assert(result == 1);
	assert(sigprocmask(SIG_SETMASK, NULL, &current) == 0);
	assert(sigismember(&current, SIGUSR1) == 1);
	result = bionic__setjmp(env.buf);
	if (!result) {
		assert(sigprocmask(SIG_UNBLOCK, &one, NULL) == 0);
		bionic__longjmp(env.buf, 42);
	}
	assert(result == 42);
	assert(sigprocmask(SIG_SETMASK, &old, &current) == 0);
	assert(sigismember(&current, SIGUSR1) == 0);
	assert(env.first == 0xa5a5a5a5);
	for (size_t i = 0; i < sizeof env.last / sizeof env.last[0]; i++)
		assert(env.last[i] == 0xa5a5a5a5);
}

struct guest_time { int32_t sec, nsec; };
extern int bionic_pthread_mutex_lock(uint32_t *);
extern int bionic_pthread_mutex_unlock(uint32_t *);
extern int bionic_pthread_mutex_destroy(uint32_t *);
extern int bionic_pthread_cond_destroy(uint32_t *);
extern int bionic_pthread_cond_timedwait(uint32_t *, uint32_t *, const struct guest_time *);
extern int bionic_pthread_cond_timedwait_monotonic(uint32_t *, uint32_t *, const struct guest_time *);
extern int bionic_pthread_cond_timedwait_relative_np(uint32_t *, uint32_t *, const struct guest_time *);
extern int bionic_sem_init(uint32_t *, int, unsigned int);
extern int bionic_sem_timedwait(uint32_t *, const struct guest_time *);
extern int bionic_sem_destroy(uint32_t *);

static void check_deadlines(void)
{
	uint32_t cond = 0, mutex = 0, sem = 0;
	struct { struct guest_time ts; int32_t guard[2]; } limit = {{0, 0}, {-1, -1}};
	assert(bionic_sem_init(&sem, 0, 0) == 0);
	assert(bionic_sem_timedwait(&sem, &limit.ts) == -1 && errno == ETIMEDOUT);
	assert(bionic_sem_destroy(&sem) == 0);
	assert(bionic_pthread_mutex_lock(&mutex) == 0);
	assert(bionic_pthread_cond_timedwait(&cond, &mutex, &limit.ts) == ETIMEDOUT);
	assert(bionic_pthread_cond_timedwait_relative_np(&cond, &mutex, &limit.ts) == ETIMEDOUT);
	struct timespec start, end;
	assert(clock_gettime(CLOCK_MONOTONIC, &start) == 0);
	limit.ts.sec = start.tv_sec;
	limit.ts.nsec = start.tv_nsec + 20000000;
	if (limit.ts.nsec >= 1000000000) {
		limit.ts.sec++;
		limit.ts.nsec -= 1000000000;
	}
	assert(bionic_pthread_cond_timedwait_monotonic(&cond, &mutex, &limit.ts) == ETIMEDOUT);
	assert(clock_gettime(CLOCK_MONOTONIC, &end) == 0);
	assert(end.tv_sec > limit.ts.sec || (end.tv_sec == limit.ts.sec && end.tv_nsec >= limit.ts.nsec));
	assert(bionic_pthread_mutex_unlock(&mutex) == 0);
	assert(bionic_pthread_cond_destroy(&cond) == 0);
	assert(bionic_pthread_mutex_destroy(&mutex) == 0);
}

extern FILE *bionic_fopen(char *, const char *);
extern FILE *bionic_fdopen(int, const char *);
extern FILE *bionic_freopen(const char *, const char *, FILE *);
extern int bionic_fflush(FILE *);
extern int bionic_fileno(FILE *);
extern int bionic_fgetpos(FILE *, int32_t *);
extern int bionic_fsetpos(FILE *, const int32_t *);
extern int bionic_fseeko64(FILE *, int64_t, int);
extern int bionic_fgetpos64(FILE *, int64_t *);
extern int bionic_fclose(FILE *);
extern size_t bionic_fwrite(const void *, size_t, size_t, FILE *);
extern size_t bionic___fread_chk(void *, size_t, size_t, FILE *, size_t);

/* Use independently specified offsets here. In particular glibc built
 * with _TIME_BITS=64 has longer timestamps and a different size field. */
struct guest_stat {
	unsigned char prefix[48];
	int64_t size;
	unsigned char blocks_and_times[40];
	uint64_t ino;
};
extern int bionic_stat(const char *, struct guest_stat *);
extern int bionic_lstat(const char *, struct guest_stat *);
extern int bionic_fstat(int, struct guest_stat *);
extern int bionic_fstatat(int, const char *, struct guest_stat *, int);
extern int bionic_fstat64(int, struct guest_stat *);

static void check_stat(const char *path, int fd)
{
	struct { struct guest_stat st; uint32_t guard[8]; } data;
	memset(&data, 0xa5, sizeof data);
	assert(bionic_stat(path, &data.st) == 0 && data.st.size == 3);
	uint64_t ino = data.st.ino;
	assert(ino != 0);
	memset(&data.st, 0, sizeof data.st);
	assert(bionic_lstat(path, &data.st) == 0 && data.st.size == 3 && data.st.ino == ino);
	memset(&data.st, 0, sizeof data.st);
	assert(bionic_fstat(fd, &data.st) == 0 && data.st.size == 3 && data.st.ino == ino);
	memset(&data.st, 0, sizeof data.st);
	assert(bionic_fstatat(AT_FDCWD, path, &data.st, 0) == 0 && data.st.size == 3 && data.st.ino == ino);
	memset(&data.st, 0, sizeof data.st);
	assert(bionic_fstat64(fd, &data.st) == 0 && data.st.size == 3 && data.st.ino == ino);
	assert(bionic_fstat(-1, &data.st) == -1 && errno == EBADF && data.st.size == 3);
	for (size_t i = 0; i < sizeof data.guard / sizeof data.guard[0]; ++i)
		assert(data.guard[i] == 0xa5a5a5a5);
}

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
	check_stat(path, fd);
	int64_t large;
	assert(bionic_fseeko64(fp, INT64_C(1) << 33, SEEK_SET) == 0);
	assert(bionic_fgetpos64(fp, &large) == 0 && large == (INT64_C(1) << 33));
	assert(bionic_fgetpos(fp, &pos.offset) == -1 && errno == EOVERFLOW && pos.offset == 0);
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
extern BIONIC_PCS double bionic_difftime(int32_t, int32_t);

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
	assert(bionic_difftime(41, -1) == 42.0);
}

int main(void)
{
	check_error_messages();
	check_signals();
	check_jumps();
	check_deadlines();
	check_files();
	check_math();
	puts("ARM libc tests passed");
	return 0;
}
