#include <errno.h>
#include <grp.h>
#include <malloc.h>
#include <pwd.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <time.h>

#include "../generated_headers/android_os_Process.h"

JNIEXPORT jlong JNICALL Java_android_os_Process_nativeHeapBytes(JNIEnv *env, jclass cls, jboolean allocated, jboolean free_bytes)
{
	/* glibc tracks allocations backed by dedicated mmap regions separately
	 * from live arena blocks. Neither counter includes the managed ART heap. */
#if defined(__GLIBC__) && (__GLIBC__ > 2 || (__GLIBC__ == 2 && __GLIBC_MINOR__ >= 33))
	struct mallinfo2 info = mallinfo2();
	jlong live = (jlong)info.uordblks + info.hblkhd;
	jlong available = info.fordblks;
#else
	struct mallinfo info = mallinfo();
	jlong live = (jlong)(unsigned int)info.uordblks + (unsigned int)info.hblkhd;
	jlong available = (unsigned int)info.fordblks;
#endif
	return (allocated ? live : 0) + (free_bytes ? available : 0);
}

JNIEXPORT jboolean JNICALL Java_android_os_Process_is64Bit(JNIEnv *env, jclass this)
{
#ifdef __LP64__
	return 1;
#else
	return 0;
#endif
}

JNIEXPORT jint JNICALL Java_android_os_Process_getThreadPriority(JNIEnv *env, jclass this, jint tid)
{
	errno = 0;
	int value = getpriority(PRIO_PROCESS, tid);
	if (value == -1 && errno != 0)
		(*env)->ThrowNew(env, (*env)->FindClass(env, "java/lang/IllegalArgumentException"), "Unknown thread");
	return value;
}

JNIEXPORT void JNICALL Java_android_os_Process_nativeSetThreadPriority(JNIEnv *env, jclass this, jint tid, jint priority)
{
	// Linux applies PRIO_PROCESS to the individual task. Zero selects the caller.
	if (setpriority(PRIO_PROCESS, tid, priority) != 0) {
		int error = errno;
#ifdef __linux__
		/* Unprivileged handheld workers can lower their priority but cannot
		 * always restore it. Honour a self boost up to the real nice limit.
		 * Keep the existing priority if that is already the best permitted.
		 * Other threads, invalid requests and desktop ATL retain their errors. */
		if ((error == EACCES || error == EPERM) && priority >= -20 && priority <= 19 &&
		    (tid == 0 || tid == syscall(SYS_gettid))) {
			const char *diamond = getenv("DIAMOND_APK_ENVIRONMENT");
			struct rlimit limit;
			if (diamond && !strcmp(diamond, "1") && !getrlimit(RLIMIT_NICE, &limit)) {
				int floor = limit.rlim_cur >= 40 ? -20 : 20 - (int)limit.rlim_cur;
				errno = 0;
				int current = getpriority(PRIO_PROCESS, 0);
				if (!errno && priority < current && priority < floor &&
				    (current <= floor || !setpriority(PRIO_PROCESS, 0, floor)))
					return;
			}
		}
#endif
		const char *type = error == EACCES || error == EPERM
			? "java/lang/SecurityException" : "java/lang/IllegalArgumentException";
		(*env)->ThrowNew(env, (*env)->FindClass(env, type), strerror(error));
	}
}

JNIEXPORT jlong JNICALL Java_android_os_Process_getElapsedCpuTime(JNIEnv *env, jclass this)
{
	struct timespec now;
	if (clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &now) != 0)
		return 0;
	return now.tv_sec * 1000LL + now.tv_nsec / 1000000;
}

/* AOSP android_util_Process.cpp: a name of digits only is the id itself, any other name is looked up in the user
 * and group database of the process (on Android bionic's, here the host's); -1 if it has none */
static jint id_for_name(JNIEnv *env, jstring name, jboolean group)
{
	if (name == NULL) {
		(*env)->ThrowNew(env, (*env)->FindClass(env, "java/lang/NullPointerException"), NULL);
		return -1;
	}
	const char *str = (*env)->GetStringUTFChars(env, name, NULL);
	jint id = -1;
	size_t n = strlen(str);
	if (n > 0) {
		size_t i;
		for (i = 0; i < n && str[i] >= '0' && str[i] <= '9'; i++)
			;
		if (i == n) {
			id = atoi(str);
		} else if (group) {
			struct group *grp = getgrnam(str);
			id = grp ? grp->gr_gid : -1;
		} else {
			struct passwd *pwd = getpwnam(str);
			id = pwd ? pwd->pw_uid : -1;
		}
	}
	(*env)->ReleaseStringUTFChars(env, name, str);
	return id;
}

JNIEXPORT jint JNICALL Java_android_os_Process_getUidForName(JNIEnv *env, jclass this, jstring name)
{
	return id_for_name(env, name, JNI_FALSE);
}

JNIEXPORT jint JNICALL Java_android_os_Process_getGidForName(JNIEnv *env, jclass this, jstring name)
{
	return id_for_name(env, name, JNI_TRUE);
}
