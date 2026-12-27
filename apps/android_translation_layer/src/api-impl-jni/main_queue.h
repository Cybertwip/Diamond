/* The Java main queue and GTK share one GLib thread. A Handler can keep
 * posting immediate work forever. Give GTK's input and frame sources a turn
 * without sleeping or removing any messages from the Java queue. */
#pragma once

#include <glib.h>

typedef struct {
	GSource source;
	GMutex timer;
	gint64 deadline;
} ATLMainQueue;

static inline void atl_main_queue_finalize(GSource *source)
{
	g_mutex_clear(&((ATLMainQueue *)source)->timer);
}

static inline GSource *atl_main_queue_new(GSourceFuncs *funcs)
{
	ATLMainQueue *queue = (ATLMainQueue *)g_source_new(funcs, sizeof *queue);
	g_mutex_init(&queue->timer);
	return &queue->source;
}

static inline void atl_main_queue_begin(ATLMainQueue *queue)
{
	g_source_set_ready_time(&queue->source, -1);
	if (g_source_get_priority(&queue->source) != G_PRIORITY_DEFAULT)
		g_source_set_priority(&queue->source, G_PRIORITY_DEFAULT);
	queue->deadline = 0;
}

static inline gboolean atl_main_queue_poll(ATLMainQueue *queue, gint timeout_ms)
{
	if (timeout_ms == 0) {
		gint64 now = g_get_monotonic_time();
		if (!queue->deadline)
			queue->deadline = now + 4000; /* 4 ms per burst, starting at the first poll */
		if (now < queue->deadline)
			return FALSE;
		/* An immediately ready default-priority source would still starve
		 * GTK's redraw at G_PRIORITY_HIGH_IDLE + 20. Rejoin at that priority
		 * for one dispatch, then restore the normal priority. */
		g_source_set_priority(&queue->source, G_PRIORITY_HIGH_IDLE + 20);
		g_source_set_ready_time(&queue->source, 0);
	} else if (timeout_ms > 0) {
		/* A producer can wake us after Java marks the queue blocked and
		 * before this call. Never replace that wake with a future timeout.
		 * Use a fresh timestamp and 64-bit offsets even on 32-bit hosts. */
		g_mutex_lock(&queue->timer);
		if (g_source_get_ready_time(&queue->source) != 0)
			g_source_set_ready_time(&queue->source, g_get_monotonic_time() + (gint64)timeout_ms * 1000);
		g_mutex_unlock(&queue->timer);
	}
	return TRUE;
}

static inline void atl_main_queue_wake(ATLMainQueue *queue)
{
	g_mutex_lock(&queue->timer);
	g_source_set_ready_time(&queue->source, 0);
	g_mutex_unlock(&queue->timer);
}
