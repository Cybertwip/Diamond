// Hosted stress test only. The ARM build uses Diamond's generated bank table.
#define POOL_TOTAL_WORDS (1061027840u / 4)
static struct bank banks[] = {{0, POOL_TOTAL_WORDS - WORDS}};
