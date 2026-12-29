#include <stdarg.h>
#include <stdio.h>
#include <wchar.h>

#include "libc-stdio.h"

// Bionic standard stream support pre-M Android
// Post-M it's saner and they point to stdin/stdout/stderr symbols instead
// Legacy inline getc/putc decrement the buffer counters even for __sF.
struct bionic___sFILE bionic___sF[3] = {
#if BIONIC_ARM_STDIO
    {{[14] = 0}}, {{[14] = 1}}, {{[14] = 2}}
#else
    {{'s', 't', 'd', 'i', 'n'}},
    {{'s', 't', 'd', 'o', 'u', 't'}},
    {{'s', 't', 'd', 'e', 'r', 'r'}}
#endif
};

// these only exist in bionic AFAICT

int __srget(FILE *fp)
{
	return fgetc(bionic_file_to_glibc_file(fp));
}

int __swbuf(int c, FILE *fp)
{
	return fputc(c, bionic_file_to_glibc_file(fp));
}

// libstdc++ uses these directly for standard streams, thus we need to wrap em
// and IO_file wraps aren't enough.

int bionic_fflush(FILE *f)
{
	return fflush(bionic_file_to_glibc_file(f));
}

size_t
bionic_fwrite(const void *ptr, size_t size, size_t nmemb, FILE *stream)
{
	return fwrite(ptr, size, nmemb, bionic_file_to_glibc_file(stream));
}

int bionic_putc(int ch, FILE *f)
{
	return putc(ch, bionic_file_to_glibc_file(f));
}

#if BIONIC_ARM_STDIO
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdlib.h>

static void init_stream(struct guest_stream *guest, FILE *host)
{
	int fd = fileno(host);
	*guest = (struct guest_stream){.cursor = guest, .fd = fd <= SHRT_MAX ? fd : -1, .host = host};
}

FILE *bionic_wrap_file(FILE *host)
{
	if (!host)
		return NULL;
	struct guest_stream *guest = malloc(sizeof(*guest));
	if (!guest) {
		fclose(host);
		errno = ENOMEM;
		return NULL;
	}
	init_stream(guest, host);
	return (FILE *)(void *)guest;
}

FILE *bionic_fdopen(int fd, const char *mode)
{
	/* A failed fdopen must leave ownership of the descriptor with the caller. */
	struct guest_stream *guest = malloc(sizeof(*guest));
	if (!guest)
		return NULL;
	FILE *host = fdopen(fd, mode);
	if (!host) {
		free(guest);
		return NULL;
	}
	init_stream(guest, host);
	return (FILE *)(void *)guest;
}

FILE *bionic_tmpfile(void) { return bionic_wrap_file(tmpfile()); }
FILE *bionic_tmpfile64(void) { return bionic_wrap_file(tmpfile64()); }

int bionic_close_file(FILE *stream)
{
	struct guest_stream *guest = bionic_guest_stream(stream);
	int result = fclose(bionic_file_to_glibc_file(stream));
	free(guest);
	return result;
}

FILE *bionic_reopen_file(const char *path, const char *mode, FILE *stream, int large)
{
	struct guest_stream *guest = bionic_guest_stream(stream);
	FILE *host = bionic_file_to_glibc_file(stream);
	FILE *result = large ? freopen64(path, mode, host) : freopen(path, mode, host);
	if (!result) {
		free(guest);
		return NULL;
	}
	if (guest)
		init_stream(guest, result);
	return stream;
}

FILE *bionic_freopen64(const char *path, const char *mode, FILE *f)
{
	return bionic_reopen_file(path, mode, f, 1);
}

int32_t bionic_ftello(FILE *f)
{
	off64_t pos = ftello64(bionic_file_to_glibc_file(f));
	if (pos > INT32_MAX) {
		errno = EOVERFLOW;
		return -1;
	}
	return (int32_t)pos;
}
off64_t bionic_ftello64(FILE *f) { return ftello64(bionic_file_to_glibc_file(f)); }
int bionic_fseeko(FILE *f, int32_t off, int whence) { return fseeko64(bionic_file_to_glibc_file(f), off, whence); }
int bionic_fseeko64(FILE *f, off64_t off, int whence) { return fseeko64(bionic_file_to_glibc_file(f), off, whence); }

/* Unlike glibc's fpos_t, bionic's positions have no multibyte state. */
int bionic_fgetpos(FILE *f, int32_t *pos)
{
	int32_t offset = bionic_ftello(f);
	if (offset == -1)
		return -1;
	*pos = offset;
	return 0;
}

int bionic_fgetpos64(FILE *f, off64_t *pos)
{
	off64_t offset = bionic_ftello64(f);
	if (offset == (off64_t)-1)
		return -1;
	*pos = offset;
	return 0;
}

int bionic_fsetpos(FILE *f, const int32_t *pos) { return bionic_fseeko(f, *pos, SEEK_SET); }
int bionic_fsetpos64(FILE *f, const off64_t *pos) { return bionic_fseeko64(f, *pos, SEEK_SET); }

int bionic_fscanf(FILE *f, const char *fmt, ...)
{
	va_list args;
	va_start(args, fmt);
	int result = vfscanf(bionic_file_to_glibc_file(f), fmt, args);
	va_end(args);
	return result;
}

int bionic_fwprintf(FILE *f, const wchar_t *fmt, ...)
{
	va_list args;
	va_start(args, fmt);
	int result = vfwprintf(bionic_file_to_glibc_file(f), fmt, args);
	va_end(args);
	return result;
}
#elif defined(__GLIBC__)

// Pre-M code (e.g. libvlc) passes &__sF[n] to the stdio functions. glibc reads the FILE structure itself before
// any vtable call (fputc() checks the write buffer and calls __overflow(), which aborts with "invalid stdio
// handle"), so every function that may get a standard stream maps it, as on musl (libc-musl.c).

int bionic_fputc(int c, FILE *f) { return fputc(c, bionic_file_to_glibc_file(f)); }
int bionic_fputc_unlocked(int c, FILE *f) { return fputc_unlocked(c, bionic_file_to_glibc_file(f)); }
int bionic_putc_unlocked(int c, FILE *f) { return putc_unlocked(c, bionic_file_to_glibc_file(f)); }
int bionic_fputs(const char *s, FILE *f) { return fputs(s, bionic_file_to_glibc_file(f)); }
wint_t bionic_fputwc(wchar_t c, FILE *f) { return fputwc(c, bionic_file_to_glibc_file(f)); }
int bionic_vfprintf(FILE *f, const char *fmt, va_list ap) { return vfprintf(bionic_file_to_glibc_file(f), fmt, ap); }
int bionic_fprintf(FILE *f, const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	int ret = vfprintf(bionic_file_to_glibc_file(f), fmt, ap);
	va_end(ap);
	return ret;
}
int bionic_fgetc(FILE *f) { return fgetc(bionic_file_to_glibc_file(f)); }
int bionic_getc(FILE *f) { return getc(bionic_file_to_glibc_file(f)); }
int bionic_getc_unlocked(FILE *f) { return getc_unlocked(bionic_file_to_glibc_file(f)); }
int bionic_ungetc(int c, FILE *f) { return ungetc(c, bionic_file_to_glibc_file(f)); }
int bionic_fileno(FILE *f) { return fileno(bionic_file_to_glibc_file(f)); }
int bionic_ferror(FILE *f) { return ferror(bionic_file_to_glibc_file(f)); }
int bionic_feof(FILE *f) { return feof(bionic_file_to_glibc_file(f)); }
void bionic_clearerr(FILE *f) { clearerr(bionic_file_to_glibc_file(f)); }
void bionic_flockfile(FILE *f) { flockfile(bionic_file_to_glibc_file(f)); }
void bionic_funlockfile(FILE *f) { funlockfile(bionic_file_to_glibc_file(f)); }
int bionic_setvbuf(FILE *f, char *buf, int mode, size_t size) { return setvbuf(bionic_file_to_glibc_file(f), buf, mode, size); }
void bionic_setbuf(FILE *f, char *buf) { setbuf(bionic_file_to_glibc_file(f), buf); }

#endif

#ifdef __GLIBC__
// Wrapping internal glibc VTABLE functions to handle bionic's pre-M crap
// We define __real_IO_file_xsputn in libc.c so linker will link our library,
// it's not used however for anything.

// no such luck with bionic, we need to wrap every single function that gets passed a FILE *

extern size_t __real_IO_file_xsputn(FILE *f, const void *buf, size_t n);

size_t __wrap_IO_file_xsputn(FILE *f, const void *buf, size_t n)
{
	return __real_IO_file_xsputn(bionic_file_to_glibc_file(f), buf, n);
}

#endif
