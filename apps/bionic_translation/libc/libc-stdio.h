#ifndef LIBC_STDIO_H
#define LIBC_STDIO_H

#include <stdio.h>

#if defined(__arm__) && defined(__GLIBC__)
/* The 32-bit NDK exposed __sFILE. In particular fileno() was an inline
 * signed halfword load at offset 14, which is part of a pointer in glibc.
 * Keep guest buffers empty so inline getc/putc take __srget/__swbuf. */
#define BIONIC_ARM_STDIO 1
#include <stddef.h>
struct guest_stream {
	void *cursor;
	int readable, writable;
	short flags, fd;
	unsigned char reserved[68];
	FILE *host;
};
_Static_assert(offsetof(struct guest_stream, fd) == 14, "ARM fileno ABI");
_Static_assert(offsetof(struct guest_stream, host) == 84, "ARM FILE ABI");

FILE *bionic_wrap_file(FILE *host);
FILE *bionic_reopen_file(const char *path, const char *mode, FILE *stream, int large);
int bionic_close_file(FILE *stream);

/* A self pointer tags the otherwise unused cursor. Do not interpret a
 * native FILE (e.g. popen or a host library result) as a guest struct. */
static inline struct guest_stream *bionic_guest_stream(FILE *f)
{
	void *tag;
	if (!f)
		return NULL;
	__builtin_memcpy(&tag, f, sizeof(tag));
	return tag == f ? (struct guest_stream *)(void *)f : NULL;
}
#else
#define BIONIC_ARM_STDIO 0
#endif

struct bionic___sFILE {
#if defined(__LP64__)
	char __private[152];
#else
	char __private[84];
#endif
} __attribute__((aligned(sizeof(void *))));

extern struct bionic___sFILE bionic___sF[3];

static inline FILE *
bionic_file_to_glibc_file(FILE *f)
{
	if (f == (void *)&bionic___sF[0])
		return stdin;
	else if (f == (void *)&bionic___sF[1])
		return stdout;
	else if (f == (void *)&bionic___sF[2])
		return stderr;
#if BIONIC_ARM_STDIO
	struct guest_stream *guest = bionic_guest_stream(f);
	if (guest)
		return guest->host;
#endif
	return f;
}

#endif
