package javax.microedition.khronos.egl;

import javax.microedition.khronos.opengles.GL;

public class EGLContext {
	private static final EGL EGL_INSTANCE = new com.google.android.gles_jni.EGLImpl();
	// GLImpl retains client array buffers and extension flags for one context.
	private final GL gl = new com.google.android.gles_jni.GLImpl();
	public final long native_egl_context;

	public static EGL getEGL() {
		return EGL_INSTANCE;
	}

	public GL getGL() {
		return gl;
	}

	public EGLContext() { this(0); }

	public EGLContext(long native_egl_context) {
		this.native_egl_context = native_egl_context;
	}

	@Override public boolean equals(Object other) {
		return other != null && getClass() == other.getClass()
		    && native_egl_context == ((EGLContext)other).native_egl_context;
	}

	@Override public int hashCode() {
		return 31 * 17 + Long.hashCode(native_egl_context);
	}
}
