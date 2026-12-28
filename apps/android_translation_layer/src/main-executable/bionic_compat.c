#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

/* for getting _r_debug out of the dynamic section */
/* this is needed by the shim bionic linker to register stuff with gdb */
#include <elf.h>
#include <link.h>

/* the dynamic section */
extern ElfW(Dyn) _DYNAMIC[];

#if defined(__arm__) && defined(__GLIBC__) && DLFO_STRUCT_HAS_EH_COUNT
/* libgcc's ARM unwinder asks the executable for the exception index. The
 * APK linker maps native libraries itself, outside glibc's link map. Look
 * up those frames first and keep glibc's lookup for host frames. This can
 * run during signal handling, so avoid dlsym and the loader lock here. */
extern unsigned long *bionic_dl_unwind_find_exidx(unsigned long *pc, int *count);

unsigned long *__gnu_Unwind_Find_exidx(unsigned long *pc, int *count)
{
	unsigned long *table = bionic_dl_unwind_find_exidx(pc, count);
	if (table)
		return table;

	struct dl_find_object obj;
	if (_dl_find_object(pc, &obj) == 0 && obj.dlfo_eh_frame && obj.dlfo_eh_count > 0) {
		*count = obj.dlfo_eh_count;
		return obj.dlfo_eh_frame;
	}
	*count = 0;
	return NULL;
}
#endif

extern struct r_debug *_r_debug_ptr;
/* this has to be called from the main executable, since that's the only one guaranteed to have the debug section filled in */
void init__r_debug()
{
#if defined(_r_debug)
	/* _r_debug is defined by glibc and is declared as extern in link.h*/
	_r_debug_ptr = &_r_debug;
#else
	int i = 0;
	ElfW(Dyn) current;

	do {
		current = _DYNAMIC[i];
		if (current.d_tag == DT_DEBUG) {
			_r_debug_ptr = (struct r_debug *)current.d_un.d_ptr;
			break;
		}
		i++;
	} while (current.d_tag != 0);

	if (!_r_debug_ptr) {
		fprintf(stderr, "error: no DEBUG tag in the dynamic section, treating this as fatal\n");
		exit(1);
	}
#endif
}

/* bionic stores some things relative to the thread pointer that are actually part of the ABI.
 * Some of these locations we can install our data at, some we cannot. Hopefully all the ones
 * any app decided are ABI are in the former category (or are compatible with glibc/musl ABI)
 *
 * So far, we've seen apps using -fstack-protect, resulting in accesses to (tp + 5).
 * this is what gnueabi programs do on x86(_64) as well, and on aarch64 we can control
 * the stack guard value (mainly to make sure it stays constant)
 */
#if defined(__arm__) || defined(__aarch64__)
/* this is the **ONLY** thread-local variable in the main executable, which means it has a well-known placement relative to the thread pointer */
/* clang-format off */
/* Keep the same word-sized bit pattern on ARM32 and AArch64. */
#define DIAMOND_BIONIC_TLS_PATTERN ((uintptr_t)UINT64_C(0x5555555555555555))
_Thread_local uintptr_t TLS[] = {
	/* these are occupied by musl/glibc internal structures */
	/* (tp - 3) =    0xXXXXXXXXXXXXXXXX */ // TLS_SLOT_STACK_MTE
	/* (tp - 2) =    0xXXXXXXXXXXXXXXXX */ // TLS_SLOT_NATIVE_BRIDGE_GUEST_STATE
	/* (tp - 1) =    0xXXXXXXXXXXXXXXXX */ // TLS_SLOT_BIONIC_TLS
	/* dtv (per spec) */
	/* (tp + 0) =    0xXXXXXXXXXXXXXXXX */ // TLS_SLOT_DTV
	/* internal on glibc, seems to be unused on musl */
	/* (tp + 1) =    0xXXXXXXXXXXXXXXXX */ // TLS_SLOT_THREAD_ID
	/* PT_TLS of main executable gets copied here (so this array!) */
	/* (tp + 2) = */ DIAMOND_BIONIC_TLS_PATTERN,   // TLS_SLOT_APP
	/* (tp + 3) = */ DIAMOND_BIONIC_TLS_PATTERN,   // TLS_SLOT_OPENGL
	/* (tp + 4) = */ DIAMOND_BIONIC_TLS_PATTERN,   // TLS_SLOT_OPENGL_API
	/* (tp + 5) = */ DIAMOND_BIONIC_TLS_PATTERN,   // TLS_SLOT_STACK_GUARD
	/* (tp + 6) = */ DIAMOND_BIONIC_TLS_PATTERN,   // TLS_SLOT_SANITIZER
	/* (tp + 7) = */ DIAMOND_BIONIC_TLS_PATTERN,   // TLS_SLOT_ART_THREAD_SELF
};
#undef DIAMOND_BIONIC_TLS_PATTERN
#elif defined(__i386__) || defined(__x86_64__)
	/*
	 * PT_TLS goes before the thread pointer but bionic's slots go after
	 * how fucked are we? let's see what an app will access on glibc/musl if it decides
	 * to consider a particular slot a part of the platform ABI:
	 */

	/* glibc (64bit): */
	/*
	 * typedef struct
	 * {
	 *	void *tcb;  // (tp + 0) TLS_SLOT_SELF
	 *
	 *	dtv_t *dtv; // (tp + 1) TLS_SLOT_THREAD_ID
	 *	void *self; // (tp + 2) TLS_SLOT_APP
	 *	int multiple_threads; // (tp + 3) TLS_SLOT_OPENGL
	 *	int gscope_flag;      // [cont]
	 *	uintptr_t sysinfo;    // (tp + 4) TLS_SLOT_OPENGL_API
         *	// it's not a coincidence that this matches, it was only on arm that google decided
         *	// they might as well have an incompatible -fstack-protect ABI
	 *	uintptr_t stack_guard;   // (tp + 5) TLS_SLOT_STACK_GUARD
	 *	uintptr_t pointer_guard; // (tp + 6) TLS_SLOT_SANITIZER
	 *	unsigned long int unused_vgetcpu_cache[2]; // (tp + 7/8) TLS_SLOT_ART_THREAD_SELF/TLS_SLOT_DTV
	 *
	 *	unsigned int feature_1; // (tp + 9) TLS_SLOT_BIONIC_TLS
	 *	int __glibc_unused1;    // [cont]
	 *	void *__private_tm[4];  // (tp + 10) TLS_SLOT_NATIVE_BRIDGE_GUEST_STATE
	 *	void *__private_ss;
	 *	unsigned long long int ssp_base;
	 *	__128bits __glibc_unused2[8][4] __attribute__ ((aligned (32)));
	 *
	 * void *__padding[8];
	 * } tcbhead_t;
	 */
	/* glibc (32bit): */
	/*
	 * typedef struct
	 * {
	 *	void *tcb;  // (tp + 0) TLS_SLOT_SELF
	 *
	 *	dtv_t *dtv; // (tp + 1) TLS_SLOT_THREAD_ID
	 *	void *self; // (tp + 2) TLS_SLOT_APP
	 *	int multiple_threads; // (tp + 3) TLS_SLOT_OPENGL
	 *	uintptr_t sysinfo;    // (tp + 4) TLS_SLOT_OPENGL_API
         *	// it's not a coincidence that this matches, it was only on arm that google decided
         *	// they might as well have an incompatible -fstack-protect ABI
	 *	uintptr_t stack_guard;   // (tp + 5) TLS_SLOT_STACK_GUARD
	 *	uintptr_t pointer_guard; // (tp + 6) TLS_SLOT_SANITIZER
	 *	int gscope_flag; // (tp + 7) TLS_SLOT_ART_THREAD_SELF
	 *
	 *	unsigned int feature_1; // (tp + 8) TLS_SLOT_DTV
	 *	void *__private_tm[3];  // (tp + 9/10) TLS_SLOT_BIONIC_TLS/TLS_SLOT_NATIVE_BRIDGE_GUEST_STATE
	 *	void *__private_ss;
	 *	unsigned long  ssp_base;
	 * } tcbhead_t;
	 */
	/* musl: */
	/*
	 * struct pthread {
	 *	struct pthread *self; // (tp + 0) TLS_SLOT_SELF
	 *	uintptr_t *dtv; // (tp + 1) TLS_SLOT_THREAD_ID
	 *	struct pthread *prev, *next; // (tp + 2/3) TLS_SLOT_APP/TLS_SLOT_OPENGL
	 *	uintptr_t sysinfo; // (tp + 4) TLS_SLOT_OPENGL_API
         *	// it's not a coincidence that this matches, it was only on arm that google decided
         *	// they might as well have an incompatible -fstack-protect ABI
	 *	uintptr_t canary;  // (tp + 5) TLS_SLOT_STACK_GUARD
	 *
	 *	int tid;           // (tp + 6) TLS_SLOT_SANITIZER
	 *	int errno_val;     // [cont]
	 *	volatile int detach_state; // (tp + 7) TLS_SLOT_ART_THREAD_SELF
	 *	volatile int cancel;       // [cont]
	 *	volatile unsigned char canceldisable, cancelasync; // (tp + 8) TLS_SLOT_DTV
	 *	unsigned char tsd_used:1;                          // [cont]
	 *	unsigned char dlerror_flag:1;                      // [cont]
	 *	unsigned char *map_base; // (tp + 9) TLS_SLOT_BIONIC_TLS
	 *	size_t map_size;         // (tp + 10) TLS_SLOT_NATIVE_BRIDGE_GUEST_STATE
	 *	void *stack;
	 *	size_t stack_size;
	 *	size_t guard_size;
	 *	void *result;
	 *	struct __ptcb *cancelbuf;
	 *	void **tsd;
	 *	struct {
	 *		volatile void *volatile head;
	 *		long off;
	 *		volatile void *volatile pending;
	 *	} robust_list;
	 *	int h_errno_val;
	 *	volatile int timer_id;
	 *	locale_t locale;
	 *	volatile int killlock[1];
	 *	char *dlerror_buf;
	 *	void *stdio_locks;
	 * };
	 */
#endif
/* clang-format on */

#if defined(__i386__) || defined(__x86_64__)
/* android_get_device_api_level() (bionic's api-level.h, libc.so since Android 10) for libraries built for
 * Android 10 or later (Google Maps' libgoogle3.so needs it), but not in libc_bio: Go's cgo runtime
 * (runtime/cgo/gcc_android.c, inittls()) looks it up with dlsym(dlopen("libc.so")) and, when it is there,
 * keeps g in TLS_SLOT_APP, (tp + 2), which on x86 is glibc's tcbhead_t.self (see the layout above). The
 * program exports it (-rdynamic): relocations, which fall back to dlsym(RTLD_DEFAULT), find it here, a lookup
 * in libc.so's own scope does not, and Go takes its pthread key path (bionic_translation libpthread.c). */
int __system_property_get(const char *name, char *value);

int android_get_device_api_level(void)
{
	char value[92] = { 0 }; /* PROP_VALUE_MAX */
	if (__system_property_get("ro.build.version.sdk", value) < 1)
		return -1;
	int api_level = atoi(value);
	return (api_level > 0) ? api_level : -1;
}
#endif
