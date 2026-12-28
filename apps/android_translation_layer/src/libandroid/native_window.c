/*
 * parts of this file originally from AOSP:
 *
 * Copyright (C) 2010 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License")
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

#define _GNU_SOURCE // memfd_create()

#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

#include <EGL/egl.h>

#include <wayland-client.h>
#include <wayland-egl.h>

#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/extensions/shape.h>

#include <vulkan/vulkan.h>
#include <vulkan/vulkan_android.h>
#include <vulkan/vulkan_wayland.h>
#include <vulkan/vulkan_xlib.h>

#include <gdk/wayland/gdkwayland.h>
#include <gdk/x11/gdkx.h>
#include <gtk/gtk.h>

// FIXME: move this together with the other stuff that doesn't belong in this file
#include <openxr/openxr.h>
#define XR_USE_PLATFORM_EGL
#include <openxr/openxr_platform.h>
#ifndef XR_REFERENCE_SPACE_TYPE_LOCAL_FLOOR_EXT
	#define XR_REFERENCE_SPACE_TYPE_LOCAL_FLOOR_EXT 1000426000
#endif

#include <dlfcn.h>
#include <errno.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>

#include <jni.h>

// FIXME: put the header in a common place
#include "../api-impl-jni/defines.h"

#include "../api-impl-jni/widgets/android_view_SurfaceView.h"
#include "native_window.h"
#include "ndk_jni.h"

/**
 * Transforms that can be applied to buffers as they are displayed to a window.
 *
 * Supported transforms are any combination of horizontal mirror, vertical
 * mirror, and clockwise 90 degree rotation, in that order. Rotations of 180
 * and 270 degrees are made up of those basic transforms.
 */
enum ANativeWindowTransform {
	ANATIVEWINDOW_TRANSFORM_IDENTITY = 0x00,
	ANATIVEWINDOW_TRANSFORM_MIRROR_HORIZONTAL = 0x01,
	ANATIVEWINDOW_TRANSFORM_MIRROR_VERTICAL = 0x02,
	ANATIVEWINDOW_TRANSFORM_ROTATE_90 = 0x04,

	ANATIVEWINDOW_TRANSFORM_ROTATE_180 = ANATIVEWINDOW_TRANSFORM_MIRROR_HORIZONTAL | ANATIVEWINDOW_TRANSFORM_MIRROR_VERTICAL,
	ANATIVEWINDOW_TRANSFORM_ROTATE_270 = ANATIVEWINDOW_TRANSFORM_ROTATE_180 | ANATIVEWINDOW_TRANSFORM_ROTATE_90,
};

/**
 * Opaque type that provides access to a native window.
 *
 * A pointer can be obtained using {@link ANativeWindow_fromSurface()}.
 */
typedef struct ANativeWindow ANativeWindow;

/**
 * Struct that represents a windows buffer.
 *
 * A pointer can be obtained using {@link ANativeWindow_lock()}.
 */
typedef struct ANativeWindow_Buffer {
	// The number of pixels that are show horizontally.
	int32_t width;

	// The number of pixels that are shown vertically.
	int32_t height;

	// The number of *pixels* that a line in the buffer takes in
	// memory. This may be >= width.
	int32_t stride;

	// The format of the buffer. One of AHARDWAREBUFFER_FORMAT_*
	int32_t format;

	// The actual bits.
	void *bits;

	// Do not touch.
	uint32_t reserved[6];
} ANativeWindow_Buffer;

/**
 * Acquire a reference on the given {@link ANativeWindow} object. This prevents the object
 * from being deleted until the reference is removed.
 */
void ANativeWindow_acquire(struct ANativeWindow *native_window)
{
	g_atomic_int_inc(&native_window->refcount); // MediaCodec's frames hold one on the main thread
}

/* the subsurface and the resize handler of ATL_DIRECT_EGL (direct_egl_window()), on the main thread */
static gboolean release_direct_egl_window(gpointer data)
{
	struct ANativeWindow *native_window = data;
	g_clear_signal_handler(&native_window->resize_handler, native_window->surface_view_widget);
	if (native_window->wayland_display) {
		wl_egl_window_destroy((struct wl_egl_window *)native_window->egl_window);
		wl_surface_destroy(native_window->wayland_surface);
	} else if (native_window->x11_display) {
		XDestroyWindow(native_window->x11_display, native_window->egl_window);
	}
	free(native_window);
	return G_SOURCE_REMOVE;
}

void ANativeWindow_release(struct ANativeWindow *native_window)
{
	if (!g_atomic_int_dec_and_test(&native_window->refcount))
		return;
	if (native_window->surface) {
		JNIEnv *env = ndk_jni_env();
		(*env)->DeleteGlobalRef(env, native_window->surface);
		if (native_window->image_reader)
			(*env)->DeleteGlobalRef(env, native_window->image_reader);
	}
	g_free(native_window->cpu.bits);
	if (native_window->remote_fd >= 0) {
		ANativeWindow_remoteSend(native_window, &(struct atl_surface_msg){.type = ATL_SURFACE_MSG_DISCONNECT}, -1);
		/* a unix socket closed with unread messages (the consumer's FRAME/RELEASE) gives the other end
		 * ECONNRESET before what it has not read yet, the DISCONNECT too, and that end then drops the last
		 * frame as for a process that ended: stop the consumer's sending, read the rest, then close */
		shutdown(native_window->remote_fd, SHUT_RDWR);
		while (recv(native_window->remote_fd, &(struct atl_surface_msg){0}, sizeof(struct atl_surface_msg), MSG_DONTWAIT) > 0)
			;
		close(native_window->remote_fd);
		for (int i = 0; i < G_N_ELEMENTS(native_window->remote_memory); i++) {
			if (native_window->remote_memory[i].map)
				munmap(native_window->remote_memory[i].map, native_window->remote_memory[i].size);
			if (native_window->remote_memory[i].fd > 0)
				close(native_window->remote_memory[i].fd);
			g_clear_object(&native_window->remote_memory[i].held);
		}
		g_mutex_clear(&native_window->remote_lock);
		free(native_window);
	} else if (native_window->resize_handler) {
		g_idle_add(release_direct_egl_window, native_window); /* ATL_DIRECT_EGL: GTK's signal, on the main thread */
	} else {
		free(native_window);
	}
}

int32_t ANativeWindow_getWidth(struct ANativeWindow *native_window)
{
	/* AOSP Surface::query(NATIVE_WINDOW_WIDTH): the size set with ANativeWindow_setBuffersGeometry(), else the
	 * consumer's default buffer size (an ImageReader's size) */
	if (native_window->image_reader)
		return native_window->cpu.width ?: native_window->width;
	if (native_window->remote_fd >= 0) {
		ANativeWindow_remoteRead(native_window, 0);
		return native_window->width;
	}
	SurfaceViewWidget *view = SURFACE_VIEW_WIDGET(native_window->surface_view_widget);
	return native_window->cpu.width ?: g_atomic_int_get(&view->buffer_width) ?: g_atomic_int_get(&view->width);
}

int32_t ANativeWindow_getHeight(struct ANativeWindow *native_window)
{
	if (native_window->image_reader)
		return native_window->cpu.height ?: native_window->height;
	if (native_window->remote_fd >= 0) {
		ANativeWindow_remoteRead(native_window, 0);
		return native_window->height;
	}
	SurfaceViewWidget *view = SURFACE_VIEW_WIDGET(native_window->surface_view_widget);
	return native_window->cpu.height ?: g_atomic_int_get(&view->buffer_height) ?: g_atomic_int_get(&view->height);
}

/* the window of a Surface of another process: messages from the widget showing it (android_view_SurfaceView.h),
 * waiting up to timeout_ms for the first one; FALSE once that process is gone */
gboolean ANativeWindow_remoteRead(struct ANativeWindow *native_window, int timeout_ms)
{
	struct atl_surface_msg msg;
	g_mutex_lock(&native_window->remote_lock);
	while (!native_window->remote_gone && poll(&(struct pollfd){.fd = native_window->remote_fd, .events = POLLIN}, 1, timeout_ms) > 0) {
		ssize_t len = recv(native_window->remote_fd, &msg, sizeof(msg), MSG_DONTWAIT);
		if (len < 0 && (errno == EAGAIN || errno == EINTR))
			continue;
		if (len != sizeof(msg)) {
			native_window->remote_gone = TRUE;
			break;
		}
		if (msg.type == ATL_SURFACE_MSG_SIZE) {
			native_window->width = msg.width;
			native_window->height = msg.height;
		} else if (native_window->remote_handler) {
			native_window->remote_handler(native_window->remote_data, &msg);
		}
		timeout_ms = 0;
	}
	g_mutex_unlock(&native_window->remote_lock);
	return !native_window->remote_gone;
}

/* a message with up to two file descriptors (SCM_RIGHTS) */
void ANativeWindow_remoteSendFds(struct ANativeWindow *native_window, const struct atl_surface_msg *msg, const int *fds, int n_fds)
{
	char control[CMSG_SPACE(2 * sizeof(int))] = {0};
	struct iovec iov = {.iov_base = (void *)msg, .iov_len = sizeof(*msg)};
	struct msghdr hdr = {.msg_iov = &iov, .msg_iovlen = 1};
	if (n_fds > 0 && n_fds <= 2) {
		hdr.msg_control = control;
		hdr.msg_controllen = CMSG_SPACE(n_fds * sizeof(int));
		struct cmsghdr *cmsg = CMSG_FIRSTHDR(&hdr);
		cmsg->cmsg_level = SOL_SOCKET;
		cmsg->cmsg_type = SCM_RIGHTS;
		cmsg->cmsg_len = CMSG_LEN(n_fds * sizeof(int));
		memcpy(CMSG_DATA(cmsg), fds, n_fds * sizeof(int));
	}
	if (!native_window->remote_gone && sendmsg(native_window->remote_fd, &hdr, MSG_NOSIGNAL) < 0)
		native_window->remote_gone = TRUE;
}

void ANativeWindow_remoteSend(struct ANativeWindow *native_window, const struct atl_surface_msg *msg, int fd)
{
	ANativeWindow_remoteSendFds(native_window, msg, &fd, fd >= 0 ? 1 : 0);
}

/* ANativeWindow_remoteRead(), with remote_lock held: a buffer of ANativeWindow_remotePresentTexture() is free again */
static void remote_memory_message(void *data, const struct atl_surface_msg *msg)
{
	struct ANativeWindow *native_window = data;
	if (msg->type == ATL_SURFACE_MSG_RELEASE && msg->index < G_N_ELEMENTS(native_window->remote_memory)) {
		native_window->remote_memory[msg->index].busy = FALSE;
		g_clear_object(&native_window->remote_memory[msg->index].held);
	}
}

/* a free buffer of the window of a Surface of another process, waiting at most 100 ms; -1 if there is none */
static int remote_free_buffer(struct ANativeWindow *native_window)
{
	gint64 end = g_get_monotonic_time() + 100000;
	int i = -1;
	if (!native_window->remote_handler)
		ANativeWindow_remoteSetHandler(native_window, remote_memory_message, native_window);
	while (i < 0) {
		for (int k = 0; k < G_N_ELEMENTS(native_window->remote_memory) && i < 0; k++)
			if (!native_window->remote_memory[k].busy)
				i = k;
		int left = (end - g_get_monotonic_time()) / 1000;
		if (i < 0 && (left <= 0 || !ANativeWindow_remoteRead(native_window, left)))
			return -1;
	}
	return i;
}

/* a frame of a hardware decoder (MediaCodec) to the window of a Surface of another process: its dmabuf planes go
 * there as they are (as AOSP's BufferQueue hands the decoder's buffer to the consumer); the texture, which owns
 * the frame, is held until that process releases the buffer */
gboolean ANativeWindow_remotePresentDmabuf(struct ANativeWindow *native_window, GdkTexture *texture, gboolean crop)
{
	const struct atl_dmabuf *dmabuf = g_object_get_data(G_OBJECT(texture), "atl-dmabuf");
	int i = remote_free_buffer(native_window);
	if (i < 0)
		return FALSE;
	typeof(native_window->remote_memory[0]) *buffer = &native_window->remote_memory[i];
	/* the memory buffer of this index is replaced there: a memory frame later sends a new one */
	buffer->width = buffer->height = 0;
	buffer->busy = TRUE;
	buffer->held = g_object_ref(texture);
	struct atl_surface_msg msg = {.type = ATL_SURFACE_MSG_BUFFER, .index = i, .width = dmabuf->width, .height = dmabuf->height,
	                              .stride = dmabuf->stride[0], .offset = dmabuf->offset[0], .fourcc = dmabuf->fourcc, .top_first = 1,
	                              .modifier = dmabuf->modifier, .n_planes = dmabuf->n_planes, .stride1 = dmabuf->stride[1],
	                              .offset1 = dmabuf->offset[1], .matrix = dmabuf->matrix, .full_range = dmabuf->full_range};
	ANativeWindow_remoteSendFds(native_window, &msg, dmabuf->fd, dmabuf->n_planes);
	ANativeWindow_remoteSend(native_window, &(struct atl_surface_msg){.type = ATL_SURFACE_MSG_PRESENT, .index = i, .crop = crop}, -1);
	return !native_window->remote_gone;
}

/* a frame drawn on the CPU (MediaCodec) to the window of a Surface of another process: the texture is copied into
 * one of three memfd buffers that process shows (rows top first); waits at most 100 ms for a free one, else the
 * frame is dropped (FALSE, as when that process is gone); crop: the scaling mode SCALE_TO_FIT_WITH_CROPPING */
gboolean ANativeWindow_remotePresentTexture(struct ANativeWindow *native_window, GdkTexture *texture, gboolean crop)
{
	int width = gdk_texture_get_width(texture);
	int height = gdk_texture_get_height(texture);
	int i = remote_free_buffer(native_window);
	if (i < 0)
		return FALSE;
	typeof(native_window->remote_memory[0]) *buffer = &native_window->remote_memory[i];
	if (buffer->width != width || buffer->height != height) {
		if (buffer->map)
			munmap(buffer->map, buffer->size);
		if (buffer->fd > 0)
			close(buffer->fd);
		buffer->map = NULL;
		buffer->size = (size_t)width * 4 * height;
		buffer->fd = memfd_create("atl-surface", MFD_CLOEXEC);
		if (buffer->fd < 0 || ftruncate(buffer->fd, buffer->size) < 0 ||
		    (buffer->map = mmap(NULL, buffer->size, PROT_READ | PROT_WRITE, MAP_SHARED, buffer->fd, 0)) == MAP_FAILED) {
			fprintf(stderr, "ANativeWindow: no buffer for a surface of another process: %m\n");
			buffer->map = NULL;
			buffer->width = buffer->height = 0;
			return FALSE;
		}
		buffer->width = width;
		buffer->height = height;
		ANativeWindow_remoteSend(native_window, &(struct atl_surface_msg){.type = ATL_SURFACE_MSG_BUFFER, .index = i, .width = width, .height = height, .stride = width * 4, .top_first = 1}, buffer->fd);
	}
	GdkTextureDownloader *downloader = gdk_texture_downloader_new(texture);
	gdk_texture_downloader_set_format(downloader, GDK_MEMORY_R8G8B8A8_PREMULTIPLIED);
	gdk_texture_downloader_download_into(downloader, buffer->map, width * 4);
	gdk_texture_downloader_free(downloader);
	buffer->busy = TRUE;
	ANativeWindow_remoteSend(native_window, &(struct atl_surface_msg){.type = ATL_SURFACE_MSG_PRESENT, .index = i, .crop = crop}, -1);
	return !native_window->remote_gone;
}

void ANativeWindow_remoteSetHandler(struct ANativeWindow *native_window, void (*handler)(void *data, const struct atl_surface_msg *msg), void *data)
{
	g_mutex_lock(&native_window->remote_lock);
	native_window->remote_handler = handler;
	native_window->remote_data = data;
	g_mutex_unlock(&native_window->remote_lock);
}

/* the Surface of an ImageReader (Surface.atl_imageReader): the producer (MediaCodec, the camera, the CPU) queues its
 * images into the reader; the window's size is the reader's, as AOSP's consumer default buffer size */
static ANativeWindow *image_reader_window(JNIEnv *env, jobject surface, jobject image_reader)
{
	struct ANativeWindow *native_window = calloc(1, sizeof(struct ANativeWindow));
	native_window->refcount = 1;
	native_window->remote_fd = -1;
	native_window->surface = (*env)->NewGlobalRef(env, surface);
	ANativeWindow_setImageReader(native_window, env, image_reader);
	return native_window;
}

/* the consumer of a window made before it had one (AMediaCodec_createPersistentInputSurface(), then
 * AMediaCodec_setInputSurface()) */
void ANativeWindow_setImageReader(struct ANativeWindow *native_window, JNIEnv *env, jobject image_reader)
{
	if (!image_reader || native_window->image_reader)
		return;
	jclass class = (*env)->GetObjectClass(env, image_reader);
	native_window->width = (*env)->CallIntMethod(env, image_reader, (*env)->GetMethodID(env, class, "getWidth", "()I"));
	native_window->height = (*env)->CallIntMethod(env, image_reader, (*env)->GetMethodID(env, class, "getHeight", "()I"));
	native_window->image_reader_usage = (*env)->CallLongMethod(env, image_reader, (*env)->GetMethodID(env, class, "getUsage", "()J"));
	native_window->image_reader = (*env)->NewGlobalRef(env, image_reader);
}

/* the window of a Surface an encoder consumes (an input surface), with or without its ImageReader yet */
ANativeWindow *ANativeWindow_fromConsumerSurface(JNIEnv *env, jobject surface)
{
	return image_reader_window(env, surface, _GET_OBJ_FIELD(surface, "atl_imageReader", "Landroid/media/ImageReader;"));
}

/* a Surface of another process (Surface.atl_endpoint): its window draws into buffers that the process showing
 * the Surface gets over a socket (egl.c) */
static ANativeWindow *remote_window_fromSurface(JNIEnv *env, jobject surface)
{
	jmethodID connect = (*env)->GetMethodID(env, (*env)->FindClass(env, "android/view/Surface"), "atl_connect", "()I");
	int fd = (*env)->CallIntMethod(env, surface, connect);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionDescribe(env);
		(*env)->ExceptionClear(env);
		return NULL;
	}
	if (fd < 0)
		return NULL;
	struct ANativeWindow *native_window = calloc(1, sizeof(struct ANativeWindow));
	native_window->refcount = 1;
	native_window->remote_fd = fd;
	g_mutex_init(&native_window->remote_lock);
	/* like the loop below for a widget of this process: wait until it is mapped */
	while (native_window->width == 0 && ANativeWindow_remoteRead(native_window, -1))
		;
	if (native_window->remote_gone) {
		ANativeWindow_release(native_window);
		return NULL;
	}
	fprintf(stderr, "ANativeWindow_fromSurface: surface of another process or of a SurfaceTexture, %dx%d\n", native_window->width, native_window->height);
	native_window->surface = (*env)->NewGlobalRef(env, surface);
	return native_window;
}

/**
 * Return the current pixel format (AHARDWAREBUFFER_FORMAT_*) of the window surface.
 *
 * \return a negative value on error.
 */
enum { /* ANativeWindow_LegacyFormat */
	WINDOW_FORMAT_RGBA_8888 = 1,
	WINDOW_FORMAT_RGBX_8888 = 2,
	WINDOW_FORMAT_RGB_565 = 4,
};

/* AOSP: the format of the window's buffers: the one given to ANativeWindow_setBuffersGeometry(), else the
 * surface's (a SurfaceView's is RGB_565 until SurfaceHolder.setFormat(), Surface.atl_format) */
int32_t ANativeWindow_getFormat(ANativeWindow *window)
{
	if (window->cpu.format)
		return window->cpu.format;
	if (!window->surface)
		return WINDOW_FORMAT_RGBA_8888;
	JNIEnv *env = ndk_jni_env();
	return (*env)->GetIntField(env, window->surface, (*env)->GetFieldID(env, (*env)->GetObjectClass(env, window->surface), "atl_format", "I"));
}

/**
 * Change the format and size of the window buffers.
 *
 * The width and height control the number of pixels in the buffers, not the
 * dimensions of the window on screen. If these are different than the
 * window's physical size, then its buffer will be scaled to match that size
 * when compositing it to the screen. The width and height must be either both zero
 * or both non-zero.
 *
 * For all of these parameters, if 0 is supplied then the window's base
 * value will come back in force.
 *
 * \param width width of the buffers in pixels.
 * \param height height of the buffers in pixels.
 * \param format one of AHARDWAREBUFFER_FORMAT_* constants.
 * \return 0 for success, or a negative value on error.
 */
/* AOSP: the size and format of the buffers from now on; 0 for width and height means the window's size, 0 for the
 * format keeps the current one */
int32_t ANativeWindow_setBuffersGeometry(ANativeWindow *window,
                                         int32_t width, int32_t height, int32_t format)
{
	if (!window || (width == 0) != (height == 0) || width < 0 || height < 0)
		return -EINVAL;
	window->cpu.width = width;
	window->cpu.height = height;
	if (format)
		window->cpu.format = format;
	return 0;
}

/**
 * Lock the window's next drawing surface for writing.
 * inOutDirtyBounds is used as an in/out parameter, upon entering the
 * function, it contains the dirty region, that is, the region the caller
 * intends to redraw. When the function returns, inOutDirtyBounds is updated
 * with the actual area the caller needs to redraw -- this region is often
 * extended by {@link ANativeWindow_lock}.
 *
 * \return 0 for success, or a negative value on error.
 */

typedef struct ARect {
	int32_t left;
	int32_t top;
	int32_t right;
	int32_t bottom;
} ARect;

/* AOSP ANativeWindow_lock(): a CPU buffer of the window's geometry for the app to draw into; the buffer is kept
 * between frames, so it holds the previous frame like the one AOSP copies back */
int32_t ANativeWindow_lock(ANativeWindow *window, ANativeWindow_Buffer *outBuffer,
                           ARect *inOutDirtyBounds)
{
	if (window->cpu.locked)
		return -EINVAL;
	int width = window->cpu.width ?: ANativeWindow_getWidth(window);
	int height = window->cpu.height ?: ANativeWindow_getHeight(window);
	int format = ANativeWindow_getFormat(window);
	if (width <= 0 || height <= 0)
		return -EINVAL;
	int bpp;
	switch (format) {
		case WINDOW_FORMAT_RGBA_8888:
		case WINDOW_FORMAT_RGBX_8888:
			bpp = 4;
			break;
		case WINDOW_FORMAT_RGB_565:
			bpp = 2;
			break;
		default:
			return -EINVAL;
	}
	size_t size = (size_t)width * height * bpp;
	if (window->cpu.size != size) {
		g_free(window->cpu.bits);
		window->cpu.bits = g_malloc0(size);
		window->cpu.size = size;
	}
	window->cpu.locked = TRUE;
	window->cpu.locked_width = width;
	window->cpu.locked_height = height;
	window->cpu.locked_format = format;
	*outBuffer = (ANativeWindow_Buffer){.width = width, .height = height, .stride = width, .format = format, .bits = window->cpu.bits};
	if (inOutDirtyBounds) /* the whole buffer is to be drawn */
		*inOutDirtyBounds = (ARect){.left = 0, .top = 0, .right = width, .bottom = height};
	return 0;
}

/**
 * Unlock the window's drawing surface after previously locking it,
 * posting the new buffer to the display.
 *
 * \return 0 for success, or a negative value on error.
 */
struct cpu_frame {
	GtkWidget *widget;
	GdkTexture *texture;
};

static gboolean present_cpu_frame(void *data)
{
	struct cpu_frame *f = data;
	surface_view_widget_set_texture(SURFACE_VIEW_WIDGET(f->widget), f->texture, FALSE); // takes the texture's reference
	g_object_unref(f->widget);
	free(f);
	return G_SOURCE_REMOVE;
}

/* the frame of a window of a SurfaceView widget of this process goes to that widget, on the main thread; takes the
 * reference on texture */
void ANativeWindow_localPresentTexture(struct ANativeWindow *native_window, GdkTexture *texture)
{
	struct cpu_frame *f = malloc(sizeof(*f));
	f->widget = g_object_ref(native_window->surface_view_widget);
	f->texture = texture;
	g_idle_add(present_cpu_frame, f);
}

/* AOSP: the drawn buffer goes to the window's consumer; here as a texture to the SurfaceView widget (on the main
 * thread) or to the widget of another process */
int32_t ANativeWindow_unlockAndPost(ANativeWindow *window)
{
	if (!window->cpu.locked)
		return -EINVAL;
	window->cpu.locked = FALSE;
	int width = window->cpu.locked_width;
	int height = window->cpu.locked_height;
	GBytes *bytes;
	GdkMemoryFormat format;
	size_t stride;
	if (window->cpu.locked_format == WINDOW_FORMAT_RGB_565) { /* GDK has no 16-bit format */
		uint8_t *rgb = g_malloc((size_t)width * height * 3);
		const uint16_t *src = window->cpu.bits;
		for (size_t i = 0; i < (size_t)width * height; i++) {
			uint16_t p = src[i];
			rgb[3 * i] = ((p >> 11) & 0x1f) * 255 / 31;
			rgb[3 * i + 1] = ((p >> 5) & 0x3f) * 255 / 63;
			rgb[3 * i + 2] = (p & 0x1f) * 255 / 31;
		}
		bytes = g_bytes_new_take(rgb, (size_t)width * height * 3);
		format = GDK_MEMORY_R8G8B8;
		stride = (size_t)width * 3;
	} else {
		bytes = g_bytes_new(window->cpu.bits, window->cpu.size);
		/* Android's RGBA_8888 buffers are premultiplied */
		format = window->cpu.locked_format == WINDOW_FORMAT_RGBX_8888 ? GDK_MEMORY_R8G8B8X8 : GDK_MEMORY_R8G8B8A8_PREMULTIPLIED;
		stride = (size_t)width * 4;
	}
	if (window->image_reader) {
		/* the reader's one plane of rows (ImageReader.queueImage()), as Surface.unlockCanvasAndPost() queues */
		JNIEnv *env = ndk_jni_env();
		jclass byte_buffer = (*env)->FindClass(env, "java/nio/ByteBuffer");
		jobject plane = (*env)->CallStaticObjectMethod(env, byte_buffer, (*env)->GetStaticMethodID(env, byte_buffer, "allocateDirect", "(I)Ljava/nio/ByteBuffer;"), (jint)g_bytes_get_size(bytes));
		memcpy((*env)->GetDirectBufferAddress(env, plane), g_bytes_get_data(bytes, NULL), g_bytes_get_size(bytes));
		g_bytes_unref(bytes);
		jobjectArray planes = (*env)->NewObjectArray(env, 1, byte_buffer, plane);
		jintArray row_strides = (*env)->NewIntArray(env, 1);
		jintArray pixel_strides = (*env)->NewIntArray(env, 1);
		(*env)->SetIntArrayRegion(env, row_strides, 0, 1, (jint[]){stride});
		(*env)->SetIntArrayRegion(env, pixel_strides, 0, 1, (jint[]){stride / width});
		(*env)->CallBooleanMethod(env, window->image_reader, (*env)->GetMethodID(env, (*env)->GetObjectClass(env, window->image_reader), "queueImage", "(J[Ljava/nio/ByteBuffer;[I[I)Z"),
		                          (jlong)g_get_monotonic_time() * 1000, planes, row_strides, pixel_strides);
		return 0;
	}
	GdkTexture *texture = gdk_memory_texture_new(width, height, format, bytes, stride);
	g_bytes_unref(bytes);
	if (window->remote_fd >= 0) {
		ANativeWindow_remotePresentTexture(window, texture, FALSE);
		g_object_unref(texture);
	} else {
		ANativeWindow_localPresentTexture(window, texture);
	}
	return 0;
}

int32_t ANativeWindow_setFrameRate(ANativeWindow *window, float frameRate, int8_t compatibility)
{
	return 0; // success
}

/* AOSP ANativeWindow.cpp: -EINVAL without a window, otherwise as setFrameRate() (there is no display mode to change) */
int32_t ANativeWindow_setFrameRateWithChangeStrategy(ANativeWindow *window, float frameRate, int8_t compatibility, int8_t changeFrameRateStrategy)
{
	if (!window)
		return -EINVAL;
	return ANativeWindow_setFrameRate(window, frameRate, compatibility);
}

/* AOSP: NATIVE_WINDOW_ALLOCATE_BUFFERS only allocates ahead of time; ATL's buffers are allocated on dequeue */
void ANativeWindow_tryAllocateBuffers(ANativeWindow *window)
{
}

/* AOSP: Surface_readFromParcel/Surface_writeToParcel of libgui, which ATL does not have (no libbinder_ndk,
 * so no AParcel either): the answer when they cannot be loaded */
#define STATUS_FAILED_TRANSACTION (INT32_MIN + 2)
int32_t ANativeWindow_readFromParcel(const void *parcel, ANativeWindow **outWindow)
{
	return STATUS_FAILED_TRANSACTION;
}

int32_t ANativeWindow_writeToParcel(ANativeWindow *window, void *parcel)
{
	return STATUS_FAILED_TRANSACTION;
}

/**
 * Set a transform that will be applied to future buffers posted to the window.
 *
 * \param transform combination of {@link ANativeWindowTransform} flags
 * \return 0 for success, or -EINVAL if \p transform is invalid
 */
int32_t ANativeWindow_setBuffersTransform(ANativeWindow *window, int32_t transform)
{
	return -1;
}

/* AOSP ANativeWindow.cpp: the dataspace the buffers are to be read with; a Surface starts with ADATASPACE_UNKNOWN */
int32_t ANativeWindow_setBuffersDataSpace(ANativeWindow *window, int32_t dataSpace)
{
	if (!window)
		return -EINVAL;
	window->dataspace = dataSpace;
	return 0;
}

int32_t ANativeWindow_getBuffersDataSpace(ANativeWindow *window)
{
	if (!window)
		return -EINVAL;
	return window->dataspace;
}

/* the dataspace the consumer prefers: ATL's consumers (GTK, SurfaceTexture) don't set one */
int32_t ANativeWindow_getBuffersDefaultDataSpace(ANativeWindow *window)
{
	if (!window)
		return -EINVAL;
	return 0; // ADATASPACE_UNKNOWN
}

void wl_registry_global_handler(void *data, struct wl_registry *registry, uint32_t name, const char *interface, uint32_t version)
{
	struct wl_subcompositor **subcompositor = data;
	printf("interface: '%s', version: %u, name: %u\n", interface, version, name);
	if (!strcmp(interface, "wl_subcompositor")) {
		*subcompositor = wl_registry_bind(registry, name, &wl_subcompositor_interface, 1);
	}
}

void wl_registry_global_handler_compositor(void *data, struct wl_registry *registry, uint32_t name, const char *interface, uint32_t version)
{
	struct wl_subcompositor **compositor = data;
	if (!strcmp(interface, "wl_compositor")) {
		*compositor = wl_registry_bind(registry, name, &wl_compositor_interface, 1);
	}
}

void wl_registry_global_remove_handler(void *data, struct wl_registry *registry, uint32_t name)
{
	printf("removed: %u\n", name);
}

static void on_resize(GtkWidget *self, gint width, gint height, ANativeWindow *native_window)
{
	if (native_window->wayland_display) {
		wl_egl_window_resize((struct wl_egl_window *)native_window->egl_window, width, height, 0, 0);
	} else if (native_window->x11_display) {
		XResizeWindow(native_window->x11_display, (Window)native_window->egl_window, width, height);
	}
}

extern GThread *main_thread_id;

/* runs func(data) on the main thread and waits for its result (ATL_DIRECT_EGL only: the main thread must not be
 * waiting for the calling thread) */
struct main_call {
	gboolean (*func)(void *data);
	void *data;
	gboolean result;
	gboolean done;
	GMutex lock;
	GCond cond;
};

static gboolean main_call_run(gpointer data)
{
	struct main_call *call = data;
	gboolean result = call->func(call->data);
	g_mutex_lock(&call->lock);
	call->result = result;
	call->done = TRUE;
	g_cond_signal(&call->cond);
	g_mutex_unlock(&call->lock);
	return G_SOURCE_REMOVE;
}

static gboolean run_on_main_thread(gboolean (*func)(void *data), void *data)
{
	if (g_thread_self() == main_thread_id)
		return func(data);
	struct main_call call = {.func = func, .data = data};
	g_mutex_init(&call.lock);
	g_cond_init(&call.cond);
	g_idle_add_full(G_PRIORITY_HIGH, main_call_run, &call, NULL);
	g_mutex_lock(&call.lock);
	while (!call.done)
		g_cond_wait(&call.cond, &call.lock);
	g_mutex_unlock(&call.lock);
	g_mutex_clear(&call.lock);
	g_cond_clear(&call.cond);
	return call.result;
}

static gboolean direct_egl_window(void *data)
{
	struct ANativeWindow *native_window = data;
	GtkWidget *surface_view_widget = native_window->surface_view_widget;
	int width = native_window->width;
	int height = native_window->height;
	graphene_point_t pos;
	double off_x;
	double off_y;
	int ret;
	static struct wl_subcompositor *wl_subcompositor = NULL;
	static struct wl_registry_listener wl_registry_listener = {
		.global = wl_registry_global_handler,
		.global_remove = wl_registry_global_remove_handler
	};
	GtkNative *native = gtk_widget_get_native(surface_view_widget);
	if (!native)
		return FALSE;
	GtkWidget *window = GTK_WIDGET(native);

	// get position of the SurfaceView widget wrt the toplevel window
	ret = gtk_widget_compute_point(surface_view_widget, window, &GRAPHENE_POINT_INIT(0, 0), &pos);
	if (!ret) // the widget left the window while waiting for its size
		return FALSE;
	// compensate for offset between the widget coordinates and the surface coordinates
	gtk_native_get_surface_transform(GTK_NATIVE(window), &off_x, &off_y);
	pos.x += off_x;
	pos.y += off_y;

	printf("XXXXX: SurfaceView widget: %p (%s), width: %d, height: %d\n", surface_view_widget, gtk_widget_get_name(surface_view_widget), width, height);
	printf("XXXXX: SurfaceView widget: x: %lf, y: %lf\n", pos.x, pos.y);
	printf("XXXXX: native offset: x: %lf, y: %lf\n", off_x, off_y);

	GdkDisplay *display = gtk_root_get_display(GTK_ROOT(window));

	if (GDK_IS_WAYLAND_DISPLAY(display)) {
		struct wl_display *wl_display = gdk_wayland_display_get_wl_display(display);
		struct wl_compositor *wl_compositor = gdk_wayland_display_get_wl_compositor(display);

		if (!wl_subcompositor) { // FIXME this assumes the wl_display doesn't change
			struct wl_registry *wl_registry = wl_display_get_registry(wl_display);
			wl_registry_add_listener(wl_registry, &wl_registry_listener, &wl_subcompositor);
			wl_display_roundtrip(wl_display);
			printf("XXX: wl_subcompositor: %p\n", wl_subcompositor);
		}

		struct wl_surface *toplevel_surface = gdk_wayland_surface_get_wl_surface(gtk_native_get_surface(GTK_NATIVE(window)));

		struct wl_surface *wayland_surface = wl_compositor_create_surface(wl_compositor);

		struct wl_subsurface *subsurface = wl_subcompositor_get_subsurface(wl_subcompositor, wayland_surface, toplevel_surface);
		wl_subsurface_set_desync(subsurface);
		wl_subsurface_set_position(subsurface, pos.x, pos.y);

#if (GTK_MAJOR_VERSION >= 4 && GTK_MINOR_VERSION >= 22)
		/* in Gtk 4.22+ we are able to do hole punching */
		wl_subsurface_place_below(subsurface, toplevel_surface);
#endif

		struct wl_region *empty_region = wl_compositor_create_region(wl_compositor);
		wl_surface_set_input_region(wayland_surface, empty_region);
		wl_region_destroy(empty_region);

		struct wl_egl_window *egl_window = wl_egl_window_create(wayland_surface, width, height);
		native_window->egl_window = (EGLNativeWindowType)egl_window;
		native_window->wayland_display = wl_display;
		native_window->wayland_surface = wayland_surface;
		printf("EGL::: wayland_surface: %p\n", wayland_surface);
	} else if (GDK_IS_X11_DISPLAY(display)) {
		/* X11 support is deprecated, which means that if we decide to switch to Gtk 5 we will lose the ability to run ATL on X11.
		 * for now, silence the warnings */
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wdeprecated-declarations"

		int major;
		int minor;

		/* Check if we support EGL */
		if (gdk_x11_display_get_egl_version(display, &major, &minor)) {
			printf("XXX: EGL version: %d.%d\n", major, minor);
		} else {
			fprintf(stderr, "ANativeWindow_fromSurface: crashing here;\n"
			                "The GTK X11 context was made using GLX, which isn't and won't be supported\n"
			                "Please use GDK_DEBUG='gl-egl' to use EGL\n");
			exit(1);
		}

		/* Get the X11 display server */
		Display *x11_display = gdk_x11_display_get_xdisplay(display);
		native_window->x11_display = x11_display;

		/* Get the top level window's X11 window ID */
		Window toplevel_window = gdk_x11_surface_get_xid(gtk_native_get_surface(GTK_NATIVE(window)));

		/*
		 * Make a new X11 window inheriting from the GTK top level window.
		 * The reason why it's first bound to the default root window and
		 * then reparented to the GTK window is because on NVIDIA drivers
		 * the GTK window selects a visual mode that's not compatible with
		 * NVIDIA's implementation of EGL for some reason.
		 */
		Window x11_window = XCreateSimpleWindow(x11_display, DefaultRootWindow(x11_display), 0, 0, width, height, 0, 0, 0xffffffff);
		XReparentWindow(x11_display, x11_window, toplevel_window, pos.x, pos.y);

		XMapWindow(x11_display, x11_window);

		/* Make the X11 window able to be clicked through */
		Region region = XCreateRegion();
		XRectangle rectangle;
		rectangle.x = 0;
		rectangle.y = 0;
		rectangle.width = 0;
		rectangle.height = 0;
		XUnionRectWithRegion(&rectangle, region, region);
		XShapeCombineRegion(x11_display, x11_window, ShapeInput, 0, 0, region, ShapeSet);
		XDestroyRegion(region);

		native_window->egl_window = (EGLNativeWindowType)x11_window;

#pragma GCC diagnostic pop
	}

	if (native_window->resize_handler == 0)
		native_window->resize_handler = g_signal_connect(surface_view_widget, "resize", G_CALLBACK(on_resize), native_window);
	return TRUE;
}

ANativeWindow *ANativeWindow_fromSurface(JNIEnv *env, jobject surface)
{
	int width;
	int height;

	/* no SurfaceView widget of this process: a Surface of another process or of a SurfaceTexture, whose buffers go
	 * over a socket to the consumer (Surface.atl_connect()); a released Surface has neither (AOSP: no native object,
	 * NULL). Waiting below for a widget to get mapped would spin forever on a NULL widget. */
	if (!_GET_LONG_FIELD(surface, "widget")) {
		jobject image_reader = _GET_OBJ_FIELD(surface, "atl_imageReader", "Landroid/media/ImageReader;");
		if (image_reader)
			return image_reader_window(env, surface, image_reader);
		return remote_window_fromSurface(env, surface);
	}

	/* AOSP android_view_Surface_getNativeWindow(): a Surface without a native surface (released, or of a
	 * SurfaceView that is not in a window) gives NULL; here that is a Surface without a widget or a SurfaceView
	 * widget outside a toplevel window. Apps call this in their render threads (GLSurfaceView's GLThread through
	 * eglCreateWindowSurface), so the widget's state comes from what the main thread keeps for them
	 * (SurfaceViewWidget.width/height/realized), not from GTK (doc/threading.md). */
	SurfaceViewWidget *surface_view_widget = surface_view_widget_of(_PTR(_GET_LONG_FIELD(surface, "widget")));
	if (!surface_view_widget || !g_atomic_int_get(&surface_view_widget->realized))
		return NULL;
	while ((width = g_atomic_int_get(&surface_view_widget->width)) == 0) {
		// FIXME: UGLY: this loop waits until the SurfaceView widget gets its size
		if (g_thread_self() == main_thread_id)
			g_main_context_iteration(g_main_context_default(), false);
		else
			g_usleep(1000);
		if (!g_atomic_int_get(&surface_view_widget->realized)) // the widget left the window while waiting for its size
			return NULL;
	}
	height = g_atomic_int_get(&surface_view_widget->height);

	struct ANativeWindow *native_window = calloc(1, sizeof(struct ANativeWindow));
	native_window->refcount = 1; // probably, 0 doesn't work
	native_window->remote_fd = -1;
	native_window->surface_view_widget = GTK_WIDGET(surface_view_widget);
	native_window->surface = (*env)->NewGlobalRef(env, surface);
	native_window->width = width;
	native_window->height = height;

	/* ATL_DIRECT_EGL: a subsurface of GTK's toplevel, made on the main thread */
	if (getenv("ATL_DIRECT_EGL") && !run_on_main_thread(direct_egl_window, native_window)) {
		ANativeWindow_release(native_window);
		return NULL;
	}
	return native_window;
}

/* AOSP native_window_jni: the Surface the window belongs to (every ATL window comes from one) */
jobject ANativeWindow_toSurface(JNIEnv *env, ANativeWindow *window)
{
	return window && window->surface ? (*env)->NewLocalRef(env, window->surface) : NULL;
}

ANativeWindow *ANativeWindow_fromSurfaceTexture(JNIEnv *env, jobject surfaceTexture)
{
	return NULL;
}

// FIXME 1.5: this most likely belongs elsewhere

static GHashTable *vk_surface_native_windows; /* under vk_surface_lock: Vulkan may be used in any thread */
static GMutex vk_surface_lock;

/* A Vulkan non-dispatchable handle is a uint64_t on ARM32 and an
 * opaque pointer on LP64. Store the handle itself, not a gpointer cast. */
static guint vk_surface_key_hash(gconstpointer key)
{
	uint64_t bits;
	G_STATIC_ASSERT(sizeof(bits) == sizeof(VkSurfaceKHR));
	memcpy(&bits, key, sizeof(bits));
	return (guint)(bits ^ (bits >> 32));
}

static gboolean vk_surface_key_equal(gconstpointer lhs, gconstpointer rhs)
{
	return *(const VkSurfaceKHR *)lhs == *(const VkSurfaceKHR *)rhs;
}

VkResult bionic_vkCreateAndroidSurfaceKHR(VkInstance instance, const VkAndroidSurfaceCreateInfoKHR *pCreateInfo, const VkAllocationCallbacks *pAllocator, VkSurfaceKHR *pSurface)
{
	VkResult ret;
	/* the host's WSI needs a Wayland or X11 surface of its own, which a window has only with ATL_DIRECT_EGL; any other
	 * window gets the swapchain of vulkan_swapchain.c, as AOSP's loader builds it on every ANativeWindow */
	if (pCreateInfo->window->remote_fd >= 0 || (!pCreateInfo->window->wayland_surface && !pCreateInfo->window->x11_display))
		return atl_vk_create_remote_surface(instance, pCreateInfo->window, pSurface);
	if (pCreateInfo->window->wayland_surface) {
		VkWaylandSurfaceCreateInfoKHR wayland_create_info = {
			.sType = VK_STRUCTURE_TYPE_WAYLAND_SURFACE_CREATE_INFO_KHR,
			.display = pCreateInfo->window->wayland_display,
			.surface = pCreateInfo->window->wayland_surface,
		};

		ret = vkCreateWaylandSurfaceKHR(instance, &wayland_create_info, pAllocator, pSurface);
	} else {
		VkXlibSurfaceCreateInfoKHR x11_create_info = {
			.sType = VK_STRUCTURE_TYPE_XLIB_SURFACE_CREATE_INFO_KHR,
			.dpy = pCreateInfo->window->x11_display,
			.window = pCreateInfo->window->egl_window,
		};

		ret = vkCreateXlibSurfaceKHR(instance, &x11_create_info, pAllocator, pSurface);
	}
	if (ret == VK_SUCCESS) {
		g_mutex_lock(&vk_surface_lock);
		if (!vk_surface_native_windows)
			vk_surface_native_windows = g_hash_table_new_full(
				vk_surface_key_hash, vk_surface_key_equal, g_free, NULL);
		VkSurfaceKHR *key = g_new(VkSurfaceKHR, 1);
		*key = *pSurface;
		g_hash_table_insert(vk_surface_native_windows, key, pCreateInfo->window);
		g_mutex_unlock(&vk_surface_lock);
	}
	return ret;
}

void bionic_vkDestroySurfaceKHR(VkInstance instance, VkSurfaceKHR surface, const VkAllocationCallbacks *pAllocator)
{
	if (atl_vk_destroy_remote_surface(surface))
		return;
	g_mutex_lock(&vk_surface_lock);
	if (vk_surface_native_windows)
		g_hash_table_remove(vk_surface_native_windows, &surface);
	g_mutex_unlock(&vk_surface_lock);
	vkDestroySurfaceKHR(instance, surface, pAllocator);
}

VkResult bionic_vkCreateInstance(VkInstanceCreateInfo *pCreateInfo, const VkAllocationCallbacks *pAllocator, VkInstance *pInstance)
{
	int original_extension_count = pCreateInfo->enabledExtensionCount;
	int new_extension_count = original_extension_count + 3;
	const char **enabled_exts = malloc(new_extension_count * sizeof(char *));
	memcpy(enabled_exts, pCreateInfo->ppEnabledExtensionNames, original_extension_count * sizeof(char *));
	enabled_exts[original_extension_count] = "VK_KHR_wayland_surface";
	enabled_exts[original_extension_count + 1] = "VK_KHR_xlib_surface";
	enabled_exts[original_extension_count + 2] = "VK_KHR_surface";

	pCreateInfo->enabledExtensionCount = new_extension_count;
	pCreateInfo->ppEnabledExtensionNames = enabled_exts;
	return vkCreateInstance(pCreateInfo, pAllocator, pInstance);
}

VkResult bionic_vkGetPhysicalDeviceSurfaceCapabilitiesKHR(VkPhysicalDevice physicalDevice, VkSurfaceKHR surface, VkSurfaceCapabilitiesKHR *pSurfaceCapabilities)
{
	if (atl_vk_remote_surface_capabilities(surface, pSurfaceCapabilities))
		return VK_SUCCESS;
	VkResult res = vkGetPhysicalDeviceSurfaceCapabilitiesKHR(physicalDevice, surface, pSurfaceCapabilities);
	if (res == VK_SUCCESS && pSurfaceCapabilities) {
		g_mutex_lock(&vk_surface_lock);
		struct ANativeWindow *native_window = vk_surface_native_windows ? g_hash_table_lookup(vk_surface_native_windows, &surface) : NULL;
		g_mutex_unlock(&vk_surface_lock);
		if (native_window) {
			pSurfaceCapabilities->currentExtent.width = ANativeWindow_getWidth(native_window);
			pSurfaceCapabilities->currentExtent.height = ANativeWindow_getHeight(native_window);
			/* MapLibre checks `supportedTransforms != VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR` and otherwise treats
			 * the surface as uninitialized. Vulkan controlled surface transforms are not directly supported in
			 * Wayland and we would need to emulated them with wl_surface::set_buffer_transform if ever needed. */
			pSurfaceCapabilities->supportedTransforms |= VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR | VK_SURFACE_TRANSFORM_ROTATE_90_BIT_KHR | VK_SURFACE_TRANSFORM_ROTATE_180_BIT_KHR | VK_SURFACE_TRANSFORM_ROTATE_270_BIT_KHR;
		}
	}
	return res;
}

PFN_vkVoidFunction bionic_vkGetInstanceProcAddr(VkInstance instance, const char *pName)
{
	/* as AOSP's loader: the functions it returns go through it too (Vulkan-Hpp asks for it again) */
	if (__unlikely__(!strcmp(pName, "vkGetInstanceProcAddr")))
		return (PFN_vkVoidFunction)bionic_vkGetInstanceProcAddr;

	if (__unlikely__(!strcmp(pName, "vkCreateInstance")))
		return (PFN_vkVoidFunction)bionic_vkCreateInstance;

	if (__unlikely__(!strcmp(pName, "vkCreateAndroidSurfaceKHR")))
		return (PFN_vkVoidFunction)bionic_vkCreateAndroidSurfaceKHR;

	if (__unlikely__(!strcmp(pName, "vkDestroySurfaceKHR")))
		return (PFN_vkVoidFunction)bionic_vkDestroySurfaceKHR;

	if (__unlikely__(!strcmp(pName, "vkGetPhysicalDeviceSurfaceCapabilitiesKHR")))
		return (PFN_vkVoidFunction)bionic_vkGetPhysicalDeviceSurfaceCapabilitiesKHR;

	PFN_vkVoidFunction remote = atl_vk_remote_proc(instance, pName);
	if (remote)
		return remote;

	return vkGetInstanceProcAddr(instance, pName);
}

// FIXME 2: this BLATANTLY belongs elsewhere

typedef XrResult (*xr_func)(...);

/* avoid hard dependency on libopenxr_loader for the three functions that we only ever call when running a VR app */
/* NOTE: our use of __builtin_va_arg_pack means this only works as long as we don't need to call a function
 * that takes an integer type shorter than int or a floating point type shorter than double */
static void *openxr_loader_handle = NULL;
static inline __attribute__((__always_inline__)) XrResult xr_lazy_call(char *func_name, ...)
{
	if (!openxr_loader_handle) {
		openxr_loader_handle = dlopen("libopenxr_loader.so.1", RTLD_LAZY);
	}

	xr_func func = dlsym(openxr_loader_handle, func_name);
	return func(__builtin_va_arg_pack());
}

static XrResult bionic_xrInitializeLoaderKHR(void *loaderInitInfo)
{
	fprintf(stderr, "STUB: xrInitializeLoaderKHR noop called\n");
	return XR_SUCCESS;
}

struct XrGraphicsBindingOpenGLESAndroidKHR {
	XrStructureType type;
	const void *next;
	EGLDisplay display;
	EGLConfig config;
	EGLContext context;
};

XrResult bionic_xrCreateSession(XrInstance instance, XrSessionCreateInfo *createInfo, XrSession *session)
{
	struct XrGraphicsBindingOpenGLESAndroidKHR *android_bind = (struct XrGraphicsBindingOpenGLESAndroidKHR *)createInfo->next;
	XrGraphicsBindingEGLMNDX egl_bind = {XR_TYPE_GRAPHICS_BINDING_EGL_MNDX};

	if (android_bind->type == XR_TYPE_GRAPHICS_BINDING_OPENGL_ES_ANDROID_KHR) {
		egl_bind.getProcAddress = eglGetProcAddress;
		egl_bind.display = android_bind->display;
		egl_bind.config = android_bind->config;
		egl_bind.context = android_bind->context;
		createInfo->next = &egl_bind;
	} else {
		fprintf(stderr, "xrCreateSession: The graphics binding type = %d\n", android_bind->type);
	}

	return xr_lazy_call("xrCreateSession", instance, createInfo, session);
}

/*
 * Intercept XrInstanceProperties and notify the user of our meta-layer.
 */
XrResult bionic_xrGetInstanceProperties(XrInstance instance, XrInstanceProperties *instanceProperties)
{
	XrResult ret = xr_lazy_call("xrGetInstanceProperties", instance, instanceProperties);

	strncat(instanceProperties->runtimeName, " (With ATL meta-layer)",
	        XR_MAX_RUNTIME_NAME_SIZE - 1 - strlen(instanceProperties->runtimeName));

	return ret;
}

XrResult bionic_xrCreateInstance(XrInstanceCreateInfo *createInfo, XrInstance *instance)
{
	/* so that we can use simpler (and faster) code, we replace extensions which we
	 * want to remove with this extension rather than delete them and copy the following
	 * extensions over
	 */
	const char *harmless_extension = "XR_KHR_opengl_es_enable";

	const char *extra_exts[] = {
		"XR_MNDX_egl_enable",
		"XR_EXT_local_floor",
	};

	const char *const *old_names = createInfo->enabledExtensionNames;
	const char **new_names;
	int new_count = createInfo->enabledExtensionCount + ARRAY_SIZE(extra_exts);

	//FIXME: Leak?
	new_names = malloc(sizeof(*new_names) * new_count);
	memcpy(new_names, old_names, createInfo->enabledExtensionCount * sizeof(*old_names));

	for (int i = 0; i < createInfo->enabledExtensionCount; i++) {
		if (!strcmp(new_names[i], "XR_KHR_android_create_instance"))
			new_names[i] = harmless_extension;
	}

	for (int i = 0; i < ARRAY_SIZE(extra_exts); i++)
		new_names[createInfo->enabledExtensionCount + i] = extra_exts[i];

	createInfo->enabledExtensionCount = new_count;
	createInfo->enabledExtensionNames = new_names;

	fprintf(stderr, "## xrCreateInstance: Enabled extensions:\n");
	for (int i = 0; i < createInfo->enabledExtensionCount; ++i)
		fprintf(stderr, "## ---- %s\n", createInfo->enabledExtensionNames[i]);

	return xr_lazy_call("xrCreateInstance", createInfo, instance);
}

XrResult bionic_xrCreateReferenceSpace(XrSession session, const XrReferenceSpaceCreateInfo *createInfo, XrSpace *space)
{
	fprintf(stderr, "xrCreateReferenceSpace(s=0x%w64x, info={rs_type=%d})\n", (uint64_t)session, createInfo->referenceSpaceType);

	//FIXME: this is sad for oculus refspace extension it assumes we have...
	if (createInfo->referenceSpaceType > 100)
		*(int *)(&createInfo->referenceSpaceType) = XR_REFERENCE_SPACE_TYPE_LOCAL_FLOOR_EXT;

	return xr_lazy_call("xrCreateReferenceSpace", session, createInfo, space);
}

/*
 * NOTE: Here we implement a NIH OpenXR API layer.
 *
 * We should make sure all our overrides are available via
 * "xrGetInstanceProcAddr" so the table below should contain
 * all our special functions.
 *
 * Maybe we should implement a proper OpenXR layer lib and inject
 * it in xrCreateInstance or extend our XR runtime in a way where
 * we won't need to help it.
 */

/*
 * HACK: The name prop here is deliberately an in-struct
 * string so we can do bsearch with plain strcmp.
 * So it must always be first.
 */
struct xr_proc_override {
	char name[64];
	PFN_xrVoidFunction *func;
};

#define XR_PROC_BIONIC(name) {#name, (void (**)(void))bionic_##name}

/* Please keep the alphabetical order */
static const struct xr_proc_override xr_proc_override_tbl[] = {
	XR_PROC_BIONIC(xrCreateInstance),
	XR_PROC_BIONIC(xrCreateReferenceSpace),
	XR_PROC_BIONIC(xrCreateSession),
	XR_PROC_BIONIC(xrGetInstanceProperties),
	XR_PROC_BIONIC(xrInitializeLoaderKHR),
};

XrResult bionic_xrGetInstanceProcAddr(XrInstance instance, const char *name, PFN_xrVoidFunction *func)
{
	printf("xrGetInstanceProcAddr(%s)\n", name);

	struct xr_proc_override *match = bsearch(name, xr_proc_override_tbl,
	                                         ARRAY_SIZE(xr_proc_override_tbl),
	                                         sizeof(xr_proc_override_tbl[0]),
	                                         (int (*)(const void *, const void *))strcmp);

	if (match) {
		*func = (PFN_xrVoidFunction)match->func;
		return XR_SUCCESS;
	}

	return xr_lazy_call("xrGetInstanceProcAddr", instance, name, func);
}

/* VK_ANDROID_external_memory_android_hardware_buffer: ATL has no AHardwareBuffer (AHardwareBuffer_allocate()
 * fails, unsupported_ndk.c), so a buffer given here can only be invalid */
VkResult bionic_vkGetAndroidHardwareBufferPropertiesANDROID(VkDevice device, const struct AHardwareBuffer *buffer,
                                                            VkAndroidHardwareBufferPropertiesANDROID *pProperties)
{
	return VK_ERROR_INVALID_EXTERNAL_HANDLE;
}

/* AOSP libvulkan exports this command of VK_EXT_image_compression_control / VK_EXT_host_image_copy
 * (api_gen.cpp: a trampoline into the device's dispatch table); the host's loader does not, so it is looked up
 * on the device, under the names it was promoted to (VK_KHR_maintenance5, Vulkan 1.4) as well */
void bionic_vkGetImageSubresourceLayout2EXT(VkDevice device, VkImage image, const VkImageSubresource2KHR *pSubresource, VkSubresourceLayout2KHR *pLayout)
{
	static const char *const names[] = {"vkGetImageSubresourceLayout2EXT", "vkGetImageSubresourceLayout2KHR", "vkGetImageSubresourceLayout2"};
	for (size_t i = 0; i < G_N_ELEMENTS(names); i++) {
		PFN_vkGetImageSubresourceLayout2KHR func = (PFN_vkGetImageSubresourceLayout2KHR)vkGetDeviceProcAddr(device, names[i]);
		if (func) {
			func(device, image, pSubresource, pLayout);
			return;
		}
	}
}

VkResult bionic_vkGetMemoryAndroidHardwareBufferANDROID(VkDevice device, const VkMemoryGetAndroidHardwareBufferInfoANDROID *pInfo,
                                                        struct AHardwareBuffer **pBuffer)
{
	return VK_ERROR_INVALID_EXTERNAL_HANDLE;
}
