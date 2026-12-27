/* Exercise the translation loader, including .init_array and .fini_array.
 * argv[1] must reside in BIONIC_LD_LIBRARY_PATH. */
#include "../linker/dlfcn.h"
#include <stdio.h>

int main(int argc, char **argv)
{
	if (argc != 2)
		return 1;
	void *handle = bionic_dlopen(argv[1], RTLD_NOW);
	if (!handle) {
		fprintf(stderr, "%s\n", bionic_dlerror());
		return 1;
	}
	int (*initialized_value)(void) = bionic_dlsym(handle, "initialized_value");
	void (*track_unload)(int *) = bionic_dlsym(handle, "track_unload");
	if (!initialized_value || !track_unload || initialized_value() != 71)
		return 2;
	int result = 0;
	track_unload(&result);
	if (bionic_dlclose(handle) || result != 29)
		return 3;
	return 0;
}
