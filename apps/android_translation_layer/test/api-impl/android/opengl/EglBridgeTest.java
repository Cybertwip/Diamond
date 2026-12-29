// SPDX-License-Identifier: GPL-3.0-only
package android.opengl;

import javax.microedition.khronos.egl.EGL10;
import junit.framework.TestCase;

public class EglBridgeTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
	}

	public void testContextClientState() {
		EGL10 egl = (EGL10) javax.microedition.khronos.egl.EGLContext.getEGL();
		assertSame(egl, javax.microedition.khronos.egl.EGLContext.getEGL());
		javax.microedition.khronos.egl.EGLContext first = new javax.microedition.khronos.egl.EGLContext(1);
		javax.microedition.khronos.egl.EGLContext second = new javax.microedition.khronos.egl.EGLContext(2);
		assertEquals(first, new javax.microedition.khronos.egl.EGLContext(1));
		assertFalse(first.equals(second));
		assertSame(first.getGL(), first.getGL());
		assertNotSame(first.getGL(), second.getGL());
		assertTrue(first.getGL() instanceof javax.microedition.khronos.opengles.GL11);
		assertTrue(egl.eglReleaseThread());
		assertSame(EGL10.EGL_NO_CONTEXT, egl.eglGetCurrentContext());
	}

	public void testNoNativePixmap() {
		EGL10 egl = (EGL10) javax.microedition.khronos.egl.EGLContext.getEGL();
		try { egl.eglCopyBuffers(EGL10.EGL_NO_DISPLAY, EGL10.EGL_NO_SURFACE, new Object()); fail(); }
		catch (UnsupportedOperationException expected) {}
		try { egl.eglCreatePixmapSurface(EGL10.EGL_NO_DISPLAY, null, new Object(), null); fail(); }
		catch (UnsupportedOperationException expected) {}
		try { EGL14.eglCopyBuffers(EGL14.EGL_NO_DISPLAY, EGL14.EGL_NO_SURFACE, 0); fail(); }
		catch (UnsupportedOperationException expected) {}
		try { EGL14.eglCreatePixmapSurface(EGL14.EGL_NO_DISPLAY, null, 0, null, 0); fail(); }
		catch (UnsupportedOperationException expected) {}
	}

	public void testBothApisConsumeSameThreadError() {
		EGL10 egl = (EGL10) javax.microedition.khronos.egl.EGLContext.getEGL();
		int[] count = { 7, 11, 12 };
		EGLConfig marker = new EGLConfig(1);
		EGLConfig[] out = { marker, marker, marker };
		assertFalse(EGL14.eglGetConfigs(EGL14.EGL_NO_DISPLAY, out, 1, 2, count, 1));
		assertEquals(7, count[0]);
		assertEquals(12, count[2]);
		assertSame(marker, out[0]);
		assertSame(marker, out[1]);
		assertEquals(EGL10.EGL_BAD_DISPLAY, egl.eglGetError());
		assertEquals(EGL14.EGL_SUCCESS, EGL14.eglGetError());
		assertFalse(egl.eglGetConfigs(EGL10.EGL_NO_DISPLAY, null, 0, count));
		assertEquals(EGL14.EGL_BAD_DISPLAY, EGL14.eglGetError());
		assertTrue(egl.eglReleaseThread());
	}

	public void testArrayBoundsAndAttributeTerminator() {
		int[] n = new int[1];
		EGLConfig[] out = new EGLConfig[2];
		try {
			EGL14.eglGetConfigs(EGL14.EGL_NO_DISPLAY, out, 1, 2, n, 0);
			fail();
		} catch (IllegalArgumentException expected) {}
		try {
			EGL14.eglGetConfigs(EGL14.EGL_NO_DISPLAY, out, 0, 2, n, 1);
			fail();
		} catch (IllegalArgumentException expected) {}
		try {
			EGL14.eglChooseConfig(EGL14.EGL_NO_DISPLAY,
					new int[]{EGL14.EGL_NONE, EGL14.EGL_BLUE_SIZE, EGL14.EGL_NONE}, 1, out, 0, 1, n, 0);
			fail();
		} catch (IllegalArgumentException expected) {}
	}
}
