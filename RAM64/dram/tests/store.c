// Native tests exercise the same allocator and codec without simulating USB.
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include "hyper.c"

static struct worker w;
static struct store *store;

// Use Diamond's actual row kernel without starting physical secondary CPUs.
void smp_compute(struct worker *worker, const struct tile *tile) {
    compute_rows(worker, tile, 0);
}

static enum status command(unsigned op, unsigned pos, unsigned count) {
    w.frame.h = (struct header){.op=op, .b=pos, .n=count};
    unsigned reply=0;
    return hyper_dispatch(&w, &reply);
}

#ifdef HYPER_TEST_SLOTS
static unsigned state = 6592;

static unsigned random_word(void) {
    state ^= state << 13;
    state ^= state >> 17;
    state ^= state << 5;
    return state;
}

static void adaptive(void) {
    unsigned reply = 0;
    // This right matrix cannot fit in the fallback buffer. The solver must
    // split columns while preserving each dot product and output stride.
    for (unsigned i=0; i<CHUNK; i++) w.ram[i]=1;
    for (unsigned i=0; i<5; i++) assert(command(SAVE, i*CHUNK, CHUNK) == OK);
    w.frame.h=(struct header){.op=HYPER_MATH,.a=0,.b=CHUNK,.out=5*CHUNK,.m=20,.n=128,.k=128};
    assert(hyper_dispatch(&w,&reply) == OK);
    assert(!store->active && store->slices>1 && store->small_jobs==1);
    assert(command(LOAD, 5*CHUNK, CHUNK) == OK);
    for (unsigned i=0; i<CHUNK; i++) assert(w.ram[i]==(i<20*128 ? 128 : 0));
    assert(command(HYPER_TRIM, 0, 6*CHUNK)==OK);

    // First output fits, second fails. Roll back both, including aliases.
    for (unsigned i=0; i<CHUNK; i++) w.ram[i]=3;
    assert(command(SAVE,0,CHUNK)==OK);
    assert(command(SAVE,2*CHUNK,CHUNK)==OK);
    for (unsigned i=0; i<CHUNK; i++) w.ram[i]=(float)(random_word()&0xffffff);
    assert(command(SAVE,CHUNK,CHUNK)==OK);
    w.frame.h=(struct header){.op=HYPER_MATH+1,.out=2*CHUNK,.m=2,.n=CHUNK};
    assert(hyper_dispatch(&w,&reply)==HYPER_FULL);
    assert(!store->active && store->used==34 && store->mapped==3 && store->unique==2);
    assert(command(LOAD,2*CHUNK,CHUNK)==OK);
    for (unsigned i=0; i<CHUNK; i++) assert(w.ram[i]==3);
    assert(command(LOAD,3*CHUNK,CHUNK)==OK);
    for (unsigned i=0; i<CHUNK; i++) assert(w.ram[i]==0);
    assert(command(HYPER_TRIM,0,4*CHUNK)==OK && !store->used);
}

static void wireless(void) {
    float data[]={1,2,3,4}, result[2];
    uint32_t h[]={0x324c3652,1,ADD,1,2,0};
    struct header saved=w.frame.h;
    assert(hyper_wifi(&w,h,data,result)==7);
    assert(result[0]==4 && result[1]==6);
    h[2]=MUL;
    h[3]|=3u<<16; // previous result
    h[4]|=2u<<16; // previous right
    assert(hyper_wifi(&w,h,NULL,result)==7);
    assert(result[0]==12 && result[1]==24);
    assert(store->hits==2 && !store->active && !memcmp(&w.frame.h,&saved,sizeof saved));
    h[3]=1+(1025u<<16);
    assert(hyper_wifi(&w,h,NULL,result)==8);
    h[3]=2+(3u<<16);
    assert(hyper_wifi(&w,h,NULL,result)==8);
    h[3]=1+(3u<<16);
    hyper_wifi(&w,NULL,NULL,NULL);
    assert(hyper_wifi(&w,h,NULL,result)==8);
    assert(!store->active && !store->used && !store->unique);
}

static void collisions(void) {
    // Distinct pages can share a lookup key. Equality still needs every word.
    uint32_t a[CHUNK] = {1}, b[CHUNK] = {2};
    b[1] = ((2166136261u ^ 1u) * 16777619u) ^ ((2166136261u ^ 2u) * 16777619u);
    assert(fingerprint(a) == fingerprint(b));
    memcpy(w.ram, a, sizeof a);
    assert(command(SAVE, 0, CHUNK) == OK);
    memcpy(w.ram, b, sizeof b);
    assert(command(SAVE, CHUNK, CHUNK) == OK);
    assert(store->unique == 2 && store->used == 2);
    assert(command(LOAD, 0, CHUNK) == OK && !memcmp(w.ram, a, sizeof a));
    assert(command(LOAD, CHUNK, CHUNK) == OK && !memcmp(w.ram, b, sizeof b));
    assert(command(HYPER_TRIM, 0, 2*CHUNK) == OK);
}

static void atomicity(void) {
    uint32_t old[2 * CHUNK];
    for (unsigned i=0; i<2*CHUNK; i++) old[i]=random_word();
    assert(LIMIT == 2 * SLOTS(CHUNK));
    // One raw page shared by two logical pages, plus a second raw page.
    memcpy(w.ram, old, 4*CHUNK);
    assert(command(SAVE, 0, CHUNK) == OK);
    assert(command(SAVE, CHUNK, CHUNK) == OK);
    memcpy(w.ram, old+CHUNK, 4*CHUNK);
    assert(command(SAVE, 2*CHUNK, CHUNK) == OK);
    assert(store->used == LIMIT && store->unique == 2 && store->mapped == 3);
    assert(command(SAVE, CHUNK-16, CHUNK) == HYPER_FULL);
    assert(store->refused == 1 && store->used == LIMIT && store->mapped == 3);
    for (unsigned i=0; i<3; ++i) {
        assert(command(LOAD, i*CHUNK, CHUNK) == OK);
        assert(!memcmp(w.ram, old + (i == 2 ? CHUNK : 0), 4*CHUNK));
    }
    // At capacity, a same-cost rewrite still succeeds.
    ((uint32_t *)w.ram)[0] ^= 1;
    assert(command(SAVE, 2*CHUNK, CHUNK) == OK);
    assert(store->used == LIMIT);
    assert(command(HYPER_TRIM, 2*CHUNK, CHUNK) == OK);
    memcpy(w.ram, old+CHUNK, 4*CHUNK);
    assert(command(SAVE, CHUNK-16, CHUNK) == OK);
    assert(command(LOAD, CHUNK-16, CHUNK) == OK);
    assert(!memcmp(w.ram, old+CHUNK, 4*CHUNK));
    assert(command(HYPER_TRIM, 0, 3*CHUNK) == OK);
    assert(!store->used && !store->unique && !store->mapped);
}

static void fuzz(void) {
    uint32_t model[CHUNK*5] = {0};
    for (unsigned i=0; i<3000; i++) {
        unsigned length = 1 + random_word()%CHUNK;
        unsigned pos = random_word()%(5*CHUNK-length+1);
        unsigned pattern = random_word()%5;
        uint32_t *data = (uint32_t *)w.ram;
        for (unsigned j=0; j<length; j++)
            data[j] = pattern == 0 ? 0 : pattern == 1 ? j%31 : pattern == 2 ? i : random_word();
        enum status result = command(SAVE, pos, length);
        if (result == OK) memcpy(model+pos, data, 4*length);
        else assert(result == HYPER_FULL);
        assert(store->used <= LIMIT && store->frontier <= LIMIT+RESERVE);
        if (i%19 == 0) {
            unsigned at = (random_word()%5)*CHUNK;
            assert(command(HYPER_TRIM, at, CHUNK) == OK);
            memset(model+at, 0, 4*CHUNK);
        }
        for (unsigned page=0; page<5; page++) {
            assert(command(LOAD, page*CHUNK, CHUNK) == OK);
            assert(!memcmp(model+page*CHUNK, data, 4*CHUNK));
        }
    }
}
#else
static void wireless_window(void) {
    // Exercise the production arena and wrap the directory while chaining
    // compressed intermediates, with a public page sharing one of the inputs.
    uint32_t h[]={0x324c3652,1,ADD,64,64,0};
    float data[2*CHUNK], result[CHUNK];
    for (unsigned i=0; i<2*CHUNK; i++) data[i]=1;
    memcpy(w.ram, data, 4*CHUNK);
    assert(command(SAVE,0,CHUNK)==OK);
    for (unsigned j=0; j<400; j++) {
        if (j) h[3]=64+((((3*j-1)%WIFI_SLOTS)+1)<<16);
        assert(hyper_wifi(&w,h,data,result)==7);
        for (unsigned i=0; i<CHUNK; i++) assert(result[i]==(float)(j+2));
    }
    assert(store->hits==399 && !store->active && store->unique>300 && !store->raw);
    assert(store->used*SLOT*4 < 1u<<20);
    printf("Wi-Fi reused %u operands, %u stored pages, %u physical bytes\n",
           store->hits,store->unique,store->used*SLOT*4);
    hyper_wifi(&w,NULL,NULL,NULL);
    assert(store->unique==1 && store->mapped==1);
    assert(command(LOAD,0,CHUNK)==OK && !memcmp(w.ram,data,4*CHUNK));
    assert(command(HYPER_TRIM,0,CHUNK)==OK && !store->used);
}

static void pattern(uint32_t *p, unsigned id) {
    // Every page has different, nonzero contents. Each 64-word prefix is
    // followed by a long, repeated run, so compression alone must suffice.
    for (unsigned j=0; j<64; j++) p[j]=(id+1)*2654435761u+j;
    for (unsigned j=64; j<CHUNK; j++) p[j]=id+1;
}

static void full_window(void) {
    banks[0].start = (uintptr_t)calloc(banks[0].words, 4);
    assert(banks[0].start);
    wireless_window();
    for (unsigned i=0; i<PAGE_COUNT; i++) {
        pattern((uint32_t *)w.ram, i);
        assert(command(SAVE, i*CHUNK, CHUNK) == OK);
    }
    assert(store->unique == PAGE_COUNT && store->mapped == PAGE_COUNT && !store->raw);
    uint32_t expected[CHUNK];
    for (unsigned i=PAGE_COUNT; i--;) {
        pattern(expected, i);
        assert(command(LOAD, i*CHUNK, CHUNK) == OK);
        assert(!memcmp(w.ram, expected, sizeof expected));
    }
    printf("Verified %u distinct pages, %llu logical bytes using %u payload bytes plus metadata\n",
           store->unique, (unsigned long long)HYPER_BYTES, store->used*SLOT*4);
    assert(command(HYPER_TRIM, 0, PAGE_COUNT*CHUNK) == OK);
    assert(!store->used && !store->unique && !store->mapped);
    free((void *)banks[0].start);
}
#endif

int main(void) {
    store = (struct store *)(w.ram + HYPER_SCRATCH);
#ifdef HYPER_TEST_SLOTS
    collisions();
    atomicity();
    adaptive();
    wireless();
    fuzz();
#else
    full_window();
#endif
}
