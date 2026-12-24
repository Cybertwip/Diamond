#include <assert.h>
#include <errno.h>
#include <signal.h>
#include <dlfcn.h>
#include <malloc/malloc.h>
#include <pthread.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

enum { M=1024*1024, page=256*1024 };
static int managed(void *p) {
    malloc_zone_t *z=malloc_zone_from_ptr(p);
    return z && z->zone_name && !strcmp(z->zone_name,"HyperRAM");
}

static void *touch(void *p) {
    unsigned char *s=p;
    for (size_t i=0;i<3*M;i++) s[i]=(i*13+i/1024+1)&255;
    for (size_t i=0;i<3*M;i++) assert(s[i]==((i*13+i/1024+1)&255));
    return NULL;
}

// PowerEngine installs crash handlers in AppDelegate after the loader
// ran, then passes freshly resized font buffers directly to read(2).
static volatile sig_atomic_t expected, caught;
static void host_signal(int sig, siginfo_t *info, void *context) {
    if (expected!=sig) _exit(90);
    caught=sig;
}

static void editor_start(void) {
    struct sigaction act={.sa_sigaction=host_signal,.sa_flags=SA_SIGINFO|SA_RESTART};
    sigemptyset(&act.sa_mask);
    assert(!sigaction(SIGBUS,&act,NULL) && !sigaction(SIGSEGV,&act,NULL));
    volatile unsigned char *renderer=malloc(7*page);
    assert(managed((void *)renderer));
    renderer[12]=43;
    // Force eviction of the renderer, with a partial hole in the cache.
    void *scratch=malloc(3*page);
    unsigned char *other=malloc(4*M);
    assert(scratch && other);
    free(scratch);
    FILE *f=tmpfile();
    assert(f && !ftruncate(fileno(f),8*M));
    unsigned char *font=realloc(NULL,2*M);
    assert(font && managed(font));
    assert(pread(fileno(f),font,2*M,0)==2*M);
    font=realloc(font,8*M);
    assert(font && managed(font));
    assert(pread(fileno(f),font,8*M,0)==8*M);
    assert(renderer[12]==43);
    expected=SIGBUS;
    assert(!raise(SIGBUS) && caught==SIGBUS);
    expected=SIGSEGV;
    assert(!raise(SIGSEGV) && caught==SIGSEGV);
    expected=0;
    fclose(f);
    free(font);
    free(other);
    free((void *)renderer);
    puts("Editor startup passed");
}

int main(int argc,char **argv) {
    assert(!getenv("DYLD_INSERT_LIBRARIES"));
    assert(!strcmp(getenv("HYPERRAM_MB"),"512"));
    assert(!strcmp(getenv("HYPERRAM_PHYSICAL_MB"),"32"));
    assert(!strcmp(getenv("HYPERRAM_PHYSICAL_BYTES"),"33554432"));
    assert(!strcmp(getenv("HYPERRAM_FACTOR"),"16"));
    assert(!strcmp(getenv("HYPERRAM_BYTES"),"536870912"));
    uint64_t (*capacity)(void)=dlsym(RTLD_DEFAULT,"hyperram_capacity_bytes");
    uint64_t (*available)(void)=dlsym(RTLD_DEFAULT,"hyperram_available_bytes");
    uint64_t (*physical)(void)=dlsym(RTLD_DEFAULT,"hyperram_physical_bytes");
    assert(physical && physical()==32*M);
    assert(capacity && available && capacity()==512*M && available()==512*M);
    if (argc==2 && !strcmp(argv[1],"editor")) {editor_start(); return 0;}
    if (argc==2 && !strcmp(argv[1],"wait")) {sleep(30);return 0;}
    if (argc==2 && !strcmp(argv[1],"none")) return 0;
    if (argc==2 && !strcmp(argv[1],"fail")) return 15;
    if (argc==2 && !strcmp(argv[1],"arguments with spaces")) { puts("arguments ok"); }
    else assert(argc==1);
    void *small=malloc(16);
    assert(!managed(small));
    memset(small,42,16);
    unsigned char *a=realloc(small,5*M);
    assert(a && managed(a) && malloc_size(a)==5*M && a[15]==42);
    for (int i=0;i<5*M;i++) a[i]=(i*7)&255;
    a=realloc(a,8*M);
    assert(a && managed(a));
    for (int i=0;i<5*M;i++) assert(a[i]==((i*7)&255));
    void *b=malloc(8*M);
    void *rest=malloc(496*M);
    assert(managed(b) && managed(rest) && available()==0);
    errno=0;
    assert(!realloc(a,10*M) && errno==ENOMEM && a[1]==7);
    free(rest);
    free(b);
    a=realloc(a,2*M);
    assert(a && a[1]==7 && malloc_size(a)==2*M);
    free(a);

    unsigned char *arena=calloc(16,M);
    assert(arena && managed(arena));
    for (size_t i=0;i<16*M;i++) assert(arena[i]==0);
    pthread_t workers[4];
    for (size_t i=0;i<4;i++) assert(!pthread_create(workers+i,NULL,touch,arena+i*3*M));
    for (size_t i=0;i<4;i++) assert(!pthread_join(workers[i],NULL));
    free(arena);
    // Raw backing and compressed pages must both survive eviction.
    uint32_t *words=aligned_alloc(16384,16*M);
    assert(words && !((uintptr_t)words%16384) && managed(words));
    for (int pass=0;pass<2;pass++) {
        uint32_t x=42;
        for (size_t j=0;j<16*M/4;j++) {
            x^=x<<13; x^=x>>17; x^=x<<5;
            if (!pass) words[j]=x;
            else assert(words[j]==x);
        }
    }
    free(words);
    void *aligned;
    assert(!posix_memalign(&aligned,65536,M) && !((uintptr_t)aligned%65536));
    free(aligned);
    assert(available()==512*M);
    puts("Client passed");
}
