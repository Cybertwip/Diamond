#include "arm-pcs.h"
#include "../wrapper/verbose.h"
#include <assert.h>
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <math.h>
#include <netdb.h> // h_errno
#include <setjmp.h>
#include <signal.h>
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/user.h> // PAGE_SIZE, PAGE_SHIFT

#ifndef PAGE_SIZE
#define PAGE_SIZE PAGESIZE
#endif

struct bionic_dirent {
	uint64_t d_ino;
	int64_t d_off;
	unsigned short d_reclen;
	unsigned char d_type;
	char d_name[256];
};

#ifndef __LP64__
typedef unsigned long bionic_sigset_t;
struct bionic_sigaction {
	union {
		void (*bsa_handler)(int);
		void (*bsa_sigaction)(int, void *, void *);
	};
	bionic_sigset_t sa_mask;
	int sa_flags;
	void (*sa_restorer)(void);
};
#else // for 64bit arches, `sa_flags` is in a different place
typedef unsigned long bionic_sigset_t;
struct bionic_sigaction {
	unsigned int sa_flags;
	union {
		void (*bsa_handler)(int);
		void (*bsa_sigaction)(int, void *, void *);
	};
	bionic_sigset_t sa_mask;
	void (*sa_restorer)(void);
};
#endif

// Stuff that doesn't exist in glibc

pid_t gettid(void)
{
	return syscall(SYS_gettid);
}

int tgkill(int tgid, int tid, int sig)
{
	verbose("%d, %d, %d", tgid, tid, sig);
	return syscall(SYS_tgkill, tgid, tid, sig);
}

int tkill(int tid, int sig)
{
	verbose("%d, %d", tid, sig);
	return syscall(SYS_tkill, tid, sig);
}

// Stuff needed for runtime compatibility, but not neccessary for linking
// Also stuff that exists in glibc, but needs to be wrapped for runtime compatibility

// Some defines from app-stdio.c as per GNU linker's manual for --wrap:
//    You may wish to provide a __real_malloc function as well, so that links without the
//    --wrap option will succeed. If you do this, you should not put the definition of
//    __real_malloc in the same file as __wrap_malloc; if you do, the assembler may resolve
//    the call before the linker has a chance to wrap it to malloc.

size_t __real_IO_file_xsputn(FILE *f, const void *buf, size_t n) { return 0; }

#include "libc-ctype.h"

#ifndef __attribute_const__
#define __attribute_const__ __attribute__((const))
#endif

const unsigned int bionic___page_size = PAGE_SIZE;

__attribute_const__ int *
bionic___errno(void)
{
	return __errno_location();
}

__attribute_const__ int *
bionic___get_h_errno(void)
{
	return &h_errno;
}

#ifndef __LP64__
typedef int32_t bionic_time_t;

struct bionic_timespec {
	bionic_time_t tv_sec;
	long tv_nsec;
};

struct bionic_stat {
	unsigned long long st_dev;
	unsigned int pad0;
	unsigned long __st_ino;
	unsigned int st_mode;
	int st_nlink;
	int st_uid;
	int st_gid;
	unsigned long long st_rdev;
	unsigned int pad3;
	long long st_size;
	unsigned long st_blksize;
	unsigned long long st_blocks;
	struct bionic_timespec st_atim;
	struct bionic_timespec st_mtim;
	struct bionic_timespec st_ctim;
	unsigned long long st_ino;
};

/* Android ARM keeps 32-bit timestamps and 64-bit file sizes regardless of
 * the host's _TIME_BITS and _FILE_OFFSET_BITS. A time64 stat result extends
 * past the caller's 104 bytes. Translate all entry points, even fstat. */
#if defined(__arm__)
_Static_assert(sizeof(struct bionic_stat) == 104, "ARM stat size");
_Static_assert(offsetof(struct bionic_stat, st_size) == 48, "ARM stat size offset");
#endif

static int copy_stat(struct bionic_stat *buf, const struct stat64 *host)
{
	if (!buf) {
		errno = EFAULT;
		return -1;
	}
	*buf = (struct bionic_stat) {
		.st_dev = host->st_dev,
		.__st_ino = (unsigned long)host->st_ino,
		.st_ino = host->st_ino,
		.st_mode = host->st_mode,
		.st_nlink = host->st_nlink,
		.st_uid = host->st_uid,
		.st_gid = host->st_gid,
		.st_rdev = host->st_rdev,
		.st_size = host->st_size,
		.st_blksize = host->st_blksize,
		.st_blocks = host->st_blocks,
		.st_atim = {(bionic_time_t)host->st_atim.tv_sec, host->st_atim.tv_nsec},
		.st_mtim = {(bionic_time_t)host->st_mtim.tv_sec, host->st_mtim.tv_nsec},
		.st_ctim = {(bionic_time_t)host->st_ctim.tv_sec, host->st_ctim.tv_nsec},
	};
	return 0;
}

int bionic_stat(const char *path, struct bionic_stat *buf)
{
	struct stat64 st;
	return stat64(path, &st) == 0 ? copy_stat(buf, &st) : -1;
}

int bionic_lstat(const char *path, struct bionic_stat *buf)
{
	struct stat64 st;
	return lstat64(path, &st) == 0 ? copy_stat(buf, &st) : -1;
}

int bionic_fstat(int fd, struct bionic_stat *buf)
{
	struct stat64 st;
	return fstat64(fd, &st) == 0 ? copy_stat(buf, &st) : -1;
}

int bionic_fstatat(int fd, const char *path, struct bionic_stat *buf, int flags)
{
	struct stat64 st;
	return fstatat64(fd, path, &st, flags) == 0 ? copy_stat(buf, &st) : -1;
}
#ifdef __GLIBC__
extern __typeof__(bionic_stat) bionic_stat64 __attribute__((alias("bionic_stat")));
extern __typeof__(bionic_lstat) bionic_lstat64 __attribute__((alias("bionic_lstat")));
extern __typeof__(bionic_fstat) bionic_fstat64 __attribute__((alias("bionic_fstat")));
extern __typeof__(bionic_fstatat) bionic_fstatat64 __attribute__((alias("bionic_fstatat")));
#endif
#else
int bionic_stat(const char *restrict path, struct stat *restrict buf)
{
	verbose("%s", path);
	return stat(path, buf);
}
int bionic_lstat(const char *restrict path, struct stat *restrict buf)
{
	verbose("%s", path);
	return lstat(path, buf);
}

int bionic_fstat(int fd, struct stat *buf)
{
	verbose("%d", fd);
	return fstat(fd, buf);
}

int bionic_fstatat(int dirfd, const char *pathname, void *buf, int flags)
{
	verbose("%d, %s", dirfd, pathname);
	return fstatat(dirfd, pathname, buf, flags);
}
#endif

static void
glibc_dirent_to_bionic_dirent(const struct dirent *de, struct bionic_dirent *bde)
{
	assert(bde && de);
	*bde = (struct bionic_dirent){
	    .d_ino = de->d_ino,
	    .d_off = de->d_off,
	    .d_reclen = de->d_reclen,
	    .d_type = de->d_type,
	};
	_Static_assert(sizeof(bde->d_name) >= sizeof(de->d_name), "bionic_dirent can't hold dirent's d_name");
	/* The final record can end immediately before an unmapped page. Bound
	 * both the search and copy by d_reclen, leaving the zeroed terminator. */
	const size_t name_offset = offsetof(struct dirent, d_name);
	size_t available = de->d_reclen > name_offset ? de->d_reclen - name_offset : 0;
	if (available > sizeof(bde->d_name) - 1)
		available = sizeof(bde->d_name) - 1;
	if (available != 0)
		memcpy(bde->d_name, de->d_name, strnlen(de->d_name, available));
}

/* bionic's dirent is glibc's dirent64 (ino64, off64, reclen, type, name[256]) */
_Static_assert(sizeof(struct bionic_dirent) == sizeof(struct dirent64), "dirent64 layout differs");
_Static_assert(offsetof(struct bionic_dirent, d_ino) == offsetof(struct dirent64, d_ino), "dirent64 layout differs");
_Static_assert(offsetof(struct bionic_dirent, d_off) == offsetof(struct dirent64, d_off), "dirent64 layout differs");
_Static_assert(offsetof(struct bionic_dirent, d_reclen) == offsetof(struct dirent64, d_reclen), "dirent64 layout differs");
_Static_assert(offsetof(struct bionic_dirent, d_type) == offsetof(struct dirent64, d_type), "dirent64 layout differs");
_Static_assert(offsetof(struct bionic_dirent, d_name) == offsetof(struct dirent64, d_name), "dirent64 layout differs");

/* Like bionic, return the entry inside the stream's own buffer: it stays valid until the next readdir() on the
 * same stream. A shared static copy was overwritten by readdir() on any other stream, e.g. a nested one. */
struct bionic_dirent *
bionic_readdir(DIR *dirp)
{
	assert(dirp);
	return (struct bionic_dirent *)readdir64(dirp);
}

// readdir_r is deprecated in glibc, but as long as it exists, it makes sense to use it for implementing the bionic variant
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wdeprecated-declarations"
int bionic_readdir_r(DIR *dirp, struct bionic_dirent *entry, struct bionic_dirent **result)
{
	assert(dirp && entry && result);
	struct dirent de, *der = NULL;

	int ret;
	if ((ret = readdir_r(dirp, &de, &der)) != 0 || !der) {
		*result = NULL;
		return ret;
	}

	glibc_dirent_to_bionic_dirent(der, entry);
	*result = entry;
	return 0;
}
#pragma GCC diagnostic pop

// Need to wrap bunch of signal crap
// https://android.googlesource.com/platform/bionic/+/master/docs/32-bit-abi.md

/* Bionic's legacy sigset_t is one word. A host sigset_t can occupy 128 bytes,
 * including in the middle of a struct sigaction. Never pass app storage to libc. */
int bionic_sigemptyset(bionic_sigset_t *set)
{
	if (!set) {
		errno = EINVAL;
		return -1;
	}
	*set = 0;
	return 0;
}

int bionic_sigfillset(bionic_sigset_t *set)
{
	if (!set) {
		errno = EINVAL;
		return -1;
	}
	*set = ~0UL;
	return 0;
}

static bionic_sigset_t signal_bit(const bionic_sigset_t *set, int sig)
{
	if (!set || sig <= 0 || sig > (int)(sizeof(*set) * CHAR_BIT)) {
		errno = EINVAL;
		return 0;
	}
	return 1UL << (sig - 1);
}

int bionic_sigaddset(bionic_sigset_t *set, int sig)
{
	bionic_sigset_t bit = signal_bit(set, sig);
	if (!bit)
		return -1;
	*set |= bit;
	return 0;
}

int bionic_sigdelset(bionic_sigset_t *set, int sig)
{
	bionic_sigset_t bit = signal_bit(set, sig);
	if (!bit)
		return -1;
	*set &= ~bit;
	return 0;
}

int bionic_sigismember(const bionic_sigset_t *set, int sig)
{
	bionic_sigset_t bit = signal_bit(set, sig);
	return bit ? !!(*set & bit) : -1;
}

static void export_mask(sigset_t *host, bionic_sigset_t guest)
{
	sigemptyset(host);
	for (int sig = 1; sig <= (int)(sizeof(guest) * CHAR_BIT); sig++) {
		// Bionic reserves the first four realtime signals for the runtime.
		if ((sig < 32 || sig >= 36) && bionic_sigismember(&guest, sig))
			sigaddset(host, sig);
	}
}

static bionic_sigset_t import_mask(const sigset_t *host)
{
	bionic_sigset_t guest = 0;
	for (int sig = 1; sig <= (int)(sizeof(guest) * CHAR_BIT); sig++)
		if (sigismember(host, sig) == 1)
			bionic_sigaddset(&guest, sig);
	return guest;
}

/* ART must keep its claimed signals unblocked as well as keep its handlers
 * installed. Resolve the two entry points together before a guest handler
 * can start using sigprocmask. Standalone native programs have no ART. */
static pthread_once_t signal_chain_once = PTHREAD_ONCE_INIT;
static int (*chained_sigaction)(int, const struct sigaction *, struct sigaction *);
static int (*chained_sigprocmask)(int, const sigset_t *, sigset_t *);

static void init_signal_chain(void)
{
	chained_sigaction = dlsym(RTLD_DEFAULT, "sigchain_sigaction");
	if (!chained_sigaction)
		chained_sigaction = sigaction;
	chained_sigprocmask = dlsym(RTLD_DEFAULT, "sigchain_sigprocmask");
	if (!chained_sigprocmask)
		chained_sigprocmask = sigprocmask;
}

int bionic_pthread_sigmask(int how, const bionic_sigset_t *set, bionic_sigset_t *old)
{
	int saved_errno = errno;
	sigset_t mask = {0}, previous;
	if (set)
		export_mask(&mask, *set);
	pthread_once(&signal_chain_once, init_signal_chain);
	int ret = chained_sigprocmask(how, set ? &mask : NULL, old ? &previous : NULL);
	if (!ret && old)
		*old = import_mask(&previous);
	int error = ret ? errno : 0;
	errno = saved_errno;
	return error;
}

int bionic_sigprocmask(int how, const bionic_sigset_t *set, bionic_sigset_t *old)
{
	int error = bionic_pthread_sigmask(how, set, old);
	if (error)
		errno = error;
	return error ? -1 : 0;
}

int bionic_sigpending(bionic_sigset_t *set)
{
	if (!set) {
		errno = EFAULT;
		return -1;
	}
	sigset_t pending;
	int ret = sigpending(&pending);
	if (!ret)
		*set = import_mask(&pending);
	return ret;
}

/* Android: an app's sigaction() goes through ART's libsigchain, which keeps ART's handlers (implicit null checks,
 * stack overflow checks of compiled code) in front of the app's for the signals ART claims. Called straight, glibc's
 * sigaction() lets e.g. Gecko's crash reporter take SIGSEGV from ART, so every NullPointerException raised by an
 * implicit null check becomes a crash. Without ART in the process (no sigchain_sigaction), glibc's sigaction(). */
int bionic_sigaction(int sig, const struct bionic_sigaction *restrict act, struct bionic_sigaction *restrict oact)
{
	verbose("%d, %p, %p", sig, (void *)act, (void *)oact);

	// THREAD_SIGNAL on android used by libbacktrace
	if (sig == 33)
		sig = SIGRTMIN;

	struct sigaction goact = {0}, gact = {0};
	if (act) {
		gact.sa_handler = act->bsa_handler;
		gact.sa_flags = act->sa_flags;
		gact.sa_restorer = act->sa_restorer;

		export_mask(&gact.sa_mask, act->sa_mask);
	}

	pthread_once(&signal_chain_once, init_signal_chain);
	const int ret = chained_sigaction(sig, (act ? &gact : NULL), (oact ? &goact : NULL));

	if (!ret && oact) {
		*oact = (struct bionic_sigaction){0};
		oact->bsa_handler = goact.sa_handler;
		oact->sa_flags = goact.sa_flags;
		oact->sa_restorer = goact.sa_restorer;

		oact->sa_mask = import_mask(&goact.sa_mask);
	}

	return ret;
}

BIONIC_PCS int bionic___isfinitef(float f)
{
	return isfinite(f);
}

BIONIC_PCS int bionic___isfinite(float f)
{
	return isfinite(f);
}

void bionic___assert2(const char *file, int line, const char *function, const char *failed_expression)
{
	fprintf(stderr, "%s:%d: %s: assertion \"%s\" failed\n", file, line, function, failed_expression);
	abort();
}

/* in most if not all cases this is not what the app will use, see main-executable/bionic_compat.c */
uintptr_t bionic___stack_chk_guard = 4;

__attribute__((noreturn))
void bionic___stack_chk_fail(void)
{
	abort();
}

#include "libc-sysconf.h"

long bionic_sysconf(int name)
{
	verbose("0x%x", name);
	return sysconf(bionic_sysconf_to_glibc_sysconf(name));
}

static void
__libc_fini(int signal, void *array)
{
	void **fini_array = (void **)array;

	if (!array || (size_t)fini_array[0] != (size_t)~0)
		return;

	fini_array += 1;

	int count;
	for (count = 0; fini_array[count]; ++count)
		;

	for (; count > 0; --count) {
		const union {
			void *ptr;
			void (*fun)(void);
		} fini = {.ptr = fini_array[count]};

		if ((size_t)fini.ptr != (size_t)~0)
			fini.fun();
	}
}

struct bionic_structors {
	void (**preinit_array)(void);
	void (**init_array)(void);
	void (**fini_array)(void);
};

static const struct bionic_structors *__structors;
static void __atexit_libc_fini() { __libc_fini(0, __structors->fini_array); }

__attribute__((noreturn)) void
bionic___libc_init(void *raw_args, void (*onexit)(void), int (*slingshot)(int, char **, char **), struct bionic_structors const *const structors)
{
	// linker has already called the constructors

	union {
		struct s {
			uintptr_t argc;
			char **argv;
		} s;
		char bytes[sizeof(struct s)];
	} arg;

	memcpy(arg.bytes, raw_args, sizeof(arg.bytes));

	__structors = structors;
	if (structors->fini_array && atexit(__atexit_libc_fini)) {
		fprintf(stderr, "__cxa_atexit failed\n");
		abort();
	}

	exit(slingshot(arg.s.argc, arg.s.argv, arg.s.argv + arg.s.argc + 1));
}

#ifndef __LP64__
BIONIC_PCS double bionic_difftime(bionic_time_t end, bionic_time_t start)
{
	return difftime(end, start);
}

int bionic_clock_gettime(clockid_t clockid, struct bionic_timespec *bionic_tp)
{
	struct timespec tp;
	int ret = clock_gettime(clockid, &tp);
	if (!ret) {
		bionic_tp->tv_sec = (bionic_time_t)tp.tv_sec;
		bionic_tp->tv_nsec = tp.tv_nsec;
	}
	return ret;
}
#endif

/* position of ai_canonname and ai_addr are swapped between bionic and glibc/musl */
struct bionic_addrinfo {
	int ai_flags;           /* AI_PASSIVE, AI_CANONNAME, AI_NUMERICHOST */
	int ai_family;          /* PF_xxx */
	int ai_socktype;        /* SOCK_xxx */
	int ai_protocol;        /* 0 or IPPROTO_xxx for IPv4 and IPv6 */
	socklen_t ai_addrlen;   /* length of ai_addr */
	char *ai_canonname;     /* canonical name for hostname */
	struct sockaddr *ai_addr;    /* binary address */
	struct bionic_addrinfo *ai_next;    /* next structure in linked list */
};

int bionic_getaddrinfo(const char *hostname, const char *servname, const struct bionic_addrinfo *bionic_hints, struct bionic_addrinfo **res)
{
	struct addrinfo hints;
	if (bionic_hints) {
		memcpy(&hints, bionic_hints, sizeof(hints));
		hints.ai_canonname = bionic_hints->ai_canonname;
		hints.ai_addr = bionic_hints->ai_addr;
	}
	int result = getaddrinfo(hostname, servname, bionic_hints ? &hints : NULL, (struct addrinfo **)res);

	if(result == 0) {
		struct bionic_addrinfo *it = *res;
		while (it) {
			char *ai_canonname = ((struct addrinfo *)it)->ai_canonname;
			struct sockaddr *ai_addr = ((struct addrinfo *)it)->ai_addr;
			it->ai_canonname = ai_canonname;
			it->ai_addr = ai_addr;
			it = it->ai_next;
		}
	}
	return result;
}

/* bionic's resolver entry points with a network (netid/mark or a net context): there is only the
 * host's default network, so they resolve like getaddrinfo() */
int bionic_android_getaddrinfofornet(const char *hostname, const char *servname, const struct bionic_addrinfo *hints,
                                     unsigned netid, unsigned mark, struct bionic_addrinfo **res)
{
	(void)netid;
	(void)mark;
	return bionic_getaddrinfo(hostname, servname, hints, res);
}

struct android_net_context;
int bionic_android_getaddrinfofornetcontext(const char *hostname, const char *servname, const struct bionic_addrinfo *hints,
                                            const struct android_net_context *netcontext, struct bionic_addrinfo **res)
{
	(void)netcontext;
	return bionic_getaddrinfo(hostname, servname, hints, res);
}

void bionic_freeaddrinfo(struct bionic_addrinfo *ai)
{
	struct bionic_addrinfo *it = ai;
	while (it) {
		char *ai_canonname = it->ai_canonname;
		struct sockaddr *ai_addr = it->ai_addr;
		((struct addrinfo *)it)->ai_canonname = ai_canonname;
		((struct addrinfo *)it)->ai_addr = ai_addr;
		it = it->ai_next;
	}
	freeaddrinfo((struct addrinfo *)ai);
}

#ifdef VERBOSE_FUNCTIONS
#include "libc-verbose.h"
#endif
