#include "../src/api-impl-jni/main_queue.h"

static unsigned bursts, redraws;

static gboolean redraw(gpointer data)
{
	(void)data;
	++redraws;
	return G_SOURCE_CONTINUE;
}

/* Model a handler that always has more work. Force its time slice to
 * expire deterministically after the first poll, even under emulation. */
static gboolean dispatch(GSource *source, GSourceFunc callback, gpointer data)
{
	(void)callback;
	(void)data;
	ATLMainQueue *queue = (ATLMainQueue *)source;
	atl_main_queue_begin(queue);
	g_assert_cmpint(g_source_get_priority(source), ==, G_PRIORITY_DEFAULT);
	g_assert_false(atl_main_queue_poll(queue, 0));
	queue->deadline = 1;
	g_assert_true(atl_main_queue_poll(queue, 0));
	++bursts;
	return G_SOURCE_CONTINUE;
}

int main(void)
{
	GMainContext *context = g_main_context_new();
	GSourceFuncs callbacks = { .dispatch = dispatch, .finalize = atl_main_queue_finalize };
	GSource *source = atl_main_queue_new(&callbacks);
	ATLMainQueue *queue = (ATLMainQueue *)source;
	g_source_attach(source, context);
	GSource *paint = g_idle_source_new();
	g_source_set_priority(paint, G_PRIORITY_HIGH_IDLE + 20);
	g_source_set_callback(paint, redraw, NULL, NULL);
	g_source_attach(paint, context);
	atl_main_queue_wake(queue);
	for (unsigned i = 0; i < 10; ++i)
		g_assert_true(g_main_context_iteration(context, FALSE));
	g_assert_cmpuint(bursts, ==, 10);
	g_assert_cmpuint(redraws, ==, 9);

	atl_main_queue_begin(queue);
	g_assert_true(atl_main_queue_poll(queue, -1));
	g_assert_cmpint(g_source_get_ready_time(source), ==, -1);
	gint64 now = g_get_monotonic_time();
	g_assert_true(atl_main_queue_poll(queue, G_MAXINT));
	g_assert_cmpint(g_source_get_ready_time(source), >=, now + (gint64)G_MAXINT * 1000);
	/* Posting on another thread between MessageQueue.next() computing
	 * a timeout and entering nativePollOnce must win over that timeout. */
	atl_main_queue_wake(queue);
	g_assert_true(atl_main_queue_poll(queue, 30000));
	g_assert_cmpint(g_source_get_ready_time(source), ==, 0);
	g_source_destroy(source);
	g_source_unref(source);
	g_source_destroy(paint);
	g_source_unref(paint);
	g_main_context_unref(context);
}
