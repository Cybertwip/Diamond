/* A self-contained guest DSO. Local data, function pointers and both
 * constructors need relative relocations, including on Thumb builds. */
static int values[] = { 13, 29, 53 };
static int *volatile value = &values[1];
static int state;
static int read_value(void) { return *value; }
static int (*volatile reader)(void) = read_value;

__attribute__((constructor(101))) static void first(void)
{
	state = reader();
}

__attribute__((constructor(102))) static void second(void)
{
	state = 2 * state + values[0];
}

int initialized_value(void)
{
	return state;
}

void track_unload(int *result);
static int *unload_result;

void track_unload(int *result)
{
	unload_result = result;
}

__attribute__((destructor)) static void finish(void)
{
	if (unload_result)
		*unload_result = reader();
}
