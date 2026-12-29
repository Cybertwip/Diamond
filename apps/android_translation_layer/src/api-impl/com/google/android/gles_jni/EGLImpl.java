/*
 * parts of this file Copyright (C) 2006 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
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

package com.google.android.gles_jni;

import android.graphics.SurfaceTexture;
import android.view.Surface;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import javax.microedition.khronos.egl.*;

public class EGLImpl implements EGL10 {
	private final ThreadLocal<EGLContext> current = new ThreadLocal<>();
	private native long native_eglCreateContext(long egl_display, long egl_config, long share_context, int[] attrib_list);

	public EGLContext eglCreateContext(EGLDisplay display, EGLConfig config, EGLContext share_context, int[] attrib_list) {
		long native_egl_context = native_eglCreateContext(display.native_egl_display, config.native_egl_config, (share_context != null) ? share_context.native_egl_context : 0, attrib_list);
		if (native_egl_context == 0) {
			return EGL10.EGL_NO_CONTEXT;
		}
		return new EGLContext(native_egl_context);
	}

	// Keep the Java array layout independent of the host's EGLConfig pointer width.
	private static native boolean native_eglConfigs(long display, boolean choose, int[] attributes,
	                                                long[] handles, int[] count);
	private static native boolean native_eglReleaseThread();
	private static native boolean native_eglTerminate(long display);

	private boolean configs(EGLDisplay display, boolean choose, int[] attributes, EGLConfig[] configs, int size, int[] count) {
		if (display == null || size < 0 || (configs != null && size > configs.length) || count == null || count.length < 1)
			throw new IllegalArgumentException();
		if (attributes != null) {
			int i = 0;
			while (i < attributes.length && attributes[i] != EGL_NONE) i += 2;
			if (i >= attributes.length) throw new IllegalArgumentException("Missing EGL_NONE");
		}
		long[] handles = configs == null || size == 0 ? null : new long[size];
		boolean ok = native_eglConfigs(display.native_egl_display, choose, attributes, handles, count);
		if (ok && handles != null) {
			for (int i = 0; i < Math.min(count[0], size); i++)
				configs[i] = new EGLConfig(handles[i]);
		}
		return ok;
	}

	public boolean eglChooseConfig(EGLDisplay display, int[] attrib_list, EGLConfig[] configs, int config_size, int[] num_config) {
		return configs(display, true, attrib_list, configs, config_size, num_config);
	}

	public EGLSurface eglCreateWindowSurface(EGLDisplay display, EGLConfig config, Object native_window, int[] attrib_list) {
		Surface sur = null;
		if (native_window instanceof SurfaceView) {
			SurfaceView surfaceView = (SurfaceView)native_window;
			sur = surfaceView.getHolder().getSurface();
		} else if (native_window instanceof SurfaceHolder) {
			SurfaceHolder holder = (SurfaceHolder)native_window;
			sur = holder.getSurface();
		} else if (native_window instanceof Surface) {
			sur = (Surface)native_window;
		}

		/* AOSP _eglCreateWindowSurfaceTexture(): a new Surface on the SurfaceTexture's producer side */
		if (sur == null && native_window instanceof SurfaceTexture)
			sur = new Surface((SurfaceTexture)native_window);

		long eglSurfaceId;
		if (sur != null) {
			eglSurfaceId = native_eglCreateWindowSurface(display.native_egl_display, config.native_egl_config, sur, attrib_list);
		} else {
			throw new java.lang.UnsupportedOperationException(
			    "eglCreateWindowSurface() can only be called with an instance of "
			    + "Surface, SurfaceView, SurfaceHolder or SurfaceTexture at the moment.");
		}

		if (eglSurfaceId == 0) {
			return EGL10.EGL_NO_SURFACE;
		}
		return new EGLSurfaceImpl(eglSurfaceId);
	}

	public EGLDisplay eglGetDisplay(Object display) {
		long native_display = native_eglGetDisplay(display);
		if (native_display == 0)
			return EGL10.EGL_NO_DISPLAY;

		return new EGLDisplay(native_display);
	}

	public boolean eglInitialize(EGLDisplay display, int[] major_minor) {
		return native_eglInitialize(display.native_egl_display, major_minor);
	}

	public boolean eglGetConfigAttrib(EGLDisplay display, EGLConfig config, int attribute, int[] value) {
		return native_eglGetConfigAttrib(display.native_egl_display, config.native_egl_config, attribute, value);
	}

	public boolean eglMakeCurrent(EGLDisplay display, EGLSurface draw, EGLSurface read, EGLContext context) {
		if (!native_eglMakeCurrent(display.native_egl_display, ((EGLSurfaceImpl)draw).mEGLSurface, ((EGLSurfaceImpl)read).mEGLSurface, context.native_egl_context))
			return false;
		if (context.native_egl_context == 0)
			current.remove();
		else
			current.set(context);
		return true;
	}

	public boolean eglSwapBuffers(EGLDisplay display, EGLSurface surface) {
		return native_eglSwapBuffers(display.native_egl_display, ((EGLSurfaceImpl)surface).mEGLSurface);
	}

	public boolean eglDestroySurface(EGLDisplay display, EGLSurface surface) {
		return native_eglDestroySurface(display.native_egl_display, ((EGLSurfaceImpl)surface).mEGLSurface);
	}

	public boolean eglDestroyContext(EGLDisplay display, EGLContext context) {
		return native_eglDestroyContext(display.native_egl_display, context.native_egl_context);
	}

	public EGLSurface eglCreatePbufferSurface(EGLDisplay display, EGLConfig config, int[] attrib_list) {
		return new EGLSurfaceImpl(native_eglCreatePbufferSurface(display.native_egl_display, config.native_egl_config, attrib_list));
	}

	public EGLContext eglGetCurrentContext() {
		// EGL14 or an NDK caller may have rebound the thread in between calls.
		long handle = native_eglGetCurrentContext();
		if (handle == 0) {
			current.remove();
			return EGL10.EGL_NO_CONTEXT;
		}
		EGLContext context = current.get();
		if (context == null || context.native_egl_context != handle) {
			context = new EGLContext(handle);
			current.set(context);
		}
		return context;
	}

	public String eglQueryString(EGLDisplay display, int name) {
		return native_eglQueryString(display.native_egl_display, name);
	}

	// Android has no native pixmap object. Match the EGL14 exception contract.
	public boolean eglCopyBuffers(EGLDisplay display, EGLSurface surface, Object native_pixmap) {
		throw new UnsupportedOperationException("eglCopyBuffers");
	}
	public EGLSurface eglCreatePixmapSurface(EGLDisplay display, EGLConfig config, Object native_pixmap, int[] attrib_list) {
		throw new UnsupportedOperationException("eglCreatePixmapSurface");
	}
	public boolean eglGetConfigs(EGLDisplay display, EGLConfig[] configs, int config_size, int[] num_config) {
		return configs(display, false, null, configs, config_size, num_config);
	}
	public EGLDisplay eglGetCurrentDisplay() {
		long native_egl_display = native_eglGetCurrentDisplay();
		return native_egl_display == 0 ? EGL10.EGL_NO_DISPLAY : new EGLDisplay(native_egl_display);
	}

	public boolean eglSwapInterval(EGLDisplay display, int interval) {
		return native_eglSwapInterval(display.native_egl_display, interval);
	}
	public int eglGetError() { return native_eglGetError(); }

	/* AOSP EGLImpl.eglGetCurrentSurface()/eglQueryContext()/eglQuerySurface() (com_google_android_gles_jni_EGLImpl.cpp):
	 * straight to the EGL functions */
	public EGLSurface eglGetCurrentSurface(int readdraw) {
		long native_egl_surface = native_eglGetCurrentSurface(readdraw);
		return native_egl_surface == 0 ? EGL10.EGL_NO_SURFACE : new EGLSurfaceImpl(native_egl_surface);
	}

	public boolean eglQueryContext(EGLDisplay display, EGLContext context, int attribute, int[] value) {
		if (display == null || context == null || value == null || value.length < 1)
			throw new IllegalArgumentException();
		return native_eglQueryContext(display.native_egl_display, context.native_egl_context, attribute, value);
	}

	public boolean eglQuerySurface(EGLDisplay display, EGLSurface surface, int attribute, int[] value) {
		if (display == null || surface == null || value == null || value.length < 1)
			throw new IllegalArgumentException();
		return native_eglQuerySurface(display.native_egl_display, ((EGLSurfaceImpl)surface).mEGLSurface, attribute, value);
	}
	/**
	 * @hide *
	 */
	public boolean eglReleaseThread() {
		if (!native_eglReleaseThread())
			return false;
		current.remove();
		return true;
	}
	public boolean eglTerminate(EGLDisplay display) {
		if (display == null) throw new IllegalArgumentException();
		return native_eglTerminate(display.native_egl_display);
	}
	public boolean eglWaitGL() { return android.opengl.EGL14.eglWaitGL(); }
	public boolean eglWaitNative(int engine, Object bindTarget) { return android.opengl.EGL14.eglWaitNative(engine); }

	/** @hide EGL14 only: EGL 1.2 */
	public static native boolean native_eglBindAPI(int api);
	/** @hide EGL14 only */
	public static native int native_eglGetError();
	private native long native_eglCreateWindowSurface(long native_egl_display, long native_egl_config, Surface surface, int[] attrib_list);
	private native long native_eglGetDisplay(Object native_display);
	private native long native_eglGetCurrentContext();
	private native long native_eglGetCurrentDisplay();
	private native boolean native_eglSwapInterval(long display, int interval);
	private native long native_eglGetCurrentSurface(int readdraw);
	private native boolean native_eglQueryContext(long native_egl_display, long native_egl_context, int attribute, int[] value);
	private native boolean native_eglQuerySurface(long native_egl_display, long native_egl_surface, int attribute, int[] value);
	private native String native_eglQueryString(long native_egl_display, int name);
	private native boolean native_eglInitialize(long native_egl_display, int[] major_minor);
	private native boolean native_eglGetConfigAttrib(long native_egl_display, long native_edl_config, int attribute, int[] value);
	private native boolean native_eglMakeCurrent(long native_egl_display, long native_draw_surface, long native_read_surface, long native_context);
	private native boolean native_eglSwapBuffers(long native_egl_display, long native_surface);
	private native boolean native_eglDestroySurface(long native_egl_display, long native_surface);
	private native boolean native_eglDestroyContext(long native_egl_display, long native_context);
	private native long native_eglCreatePbufferSurface(long native_egl_display, long native_egl_config, int[] attrib_list);
}
