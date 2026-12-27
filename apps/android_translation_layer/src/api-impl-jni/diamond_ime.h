/* SPDX-License-Identifier: GPL-3.0-only */
#ifndef ATL_DIAMOND_IME_H
#define ATL_DIAMOND_IME_H

#include <gtk/gtk.h>

static inline gboolean diamond_keyboard(void)
{
	return g_strcmp0(g_getenv("DIAMOND_APK_ENVIRONMENT"), "1") == 0;
}

/* The private application tmpfs is shared with its input bridge. Publish
 * only the mode, never surrounding text, selection or password contents. */
static inline gboolean diamond_keyboard_request(char mode)
{
	return g_file_set_contents_full("/tmp/diamond-ime-request", &mode, 1,
	                                G_FILE_SET_CONTENTS_CONSISTENT, 0600, NULL);
}
#endif
