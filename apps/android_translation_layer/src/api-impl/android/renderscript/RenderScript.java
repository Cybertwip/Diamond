package android.renderscript;

import android.content.Context;
import java.util.ArrayList;

/* AOSP frameworks/base/rs/java/android/renderscript/RenderScript.java (deprecated since API 31). AOSP's context
 * lives in the RenderScript service/driver; ATL has none, so the objects of this package (Element, Type, Allocation,
 * ScriptIntrinsicBlur) are plain Java, computing like AOSP's CPU reference implementation (frameworks/rs/cpu_ref).
 * Not provided: custom scripts (ScriptC), the other intrinsics, 2D/3D/cubemap and mipmaps. */
public class RenderScript {
	public static final int CREATE_FLAG_NONE = 0;
	public static final int CREATE_FLAG_LOW_LATENCY = 2;
	public static final int CREATE_FLAG_LOW_POWER = 4;
	public static final int CREATE_FLAG_WAIT_FOR_ATTACH = 8;
	private static final ArrayList<RenderScript> sProcessContexts = new ArrayList<>();
	private final boolean mProcessContext;
	private final int mSdkVersion;
	private final ContextType mContextType;
	private final int mFlags;
	private volatile boolean mDestroyed;
	private RSMessageHandler mMessageHandler;

	private RenderScript(int sdkVersion, ContextType type, int flags, boolean processContext) {
		if ((flags & ~(CREATE_FLAG_LOW_LATENCY | CREATE_FLAG_LOW_POWER | CREATE_FLAG_WAIT_FOR_ATTACH)) != 0)
			throw new RSIllegalArgumentException("Invalid flags passed.");
		mSdkVersion = sdkVersion;
		mContextType = java.util.Objects.requireNonNull(type);
		mFlags = flags;
		mProcessContext = processContext;
	}

	public static RenderScript create(Context ctx) {
		return create(ctx, ContextType.NORMAL);
	}

	public enum ContextType {
		NORMAL(0),
		DEBUG(1),
		PROFILE(2);

		int mID;

		ContextType(int id) {
			mID = id;
		}
	}

	public static RenderScript create(Context ctx, ContextType ct) {
		return create(ctx, ct, CREATE_FLAG_NONE);
	}

	public static RenderScript create(Context ctx, ContextType ct, int flags) {
		return create(ctx.getApplicationInfo().targetSdkVersion, ct, flags);
	}

	/** @hide Compatibility entry point used by RenderScriptThunker. */
	public static RenderScript create(Context ctx, int sdkVersion) {
		return create(sdkVersion, ContextType.NORMAL, CREATE_FLAG_NONE);
	}

	/* Starting with target API 23 equivalent requests share a process context.
	 * Driver hints distinguish requests even though the blur runs on the CPU. */
	private static RenderScript create(int sdkVersion, ContextType ct, int flags) {
		if (sdkVersion < 23)
			return new RenderScript(sdkVersion, ct, flags, false);
		synchronized (sProcessContexts) {
			for (RenderScript rs : sProcessContexts)
				if (rs.mSdkVersion == sdkVersion && rs.mContextType == ct && rs.mFlags == flags)
					return rs;
			RenderScript rs = new RenderScript(sdkVersion, ct, flags, true);
			sProcessContexts.add(rs);
			return rs;
		}
	}

	public static RenderScript createMultiContext(Context ctx, ContextType ct, int flags, int sdkVersion) {
		return new RenderScript(sdkVersion, ct, flags, false);
	}

	void validate() {
		if (mDestroyed) {
			throw new RSInvalidStateException("Calling RS with an invalid or destroyed context.");
		}
	}

	public void destroy() {
		if (mProcessContext)
			return;
		validate();
		mDestroyed = true;
		mMessageHandler = null;
	}

	public static void releaseAllContexts() {
		synchronized (sProcessContexts) {
			for (RenderScript rs : sProcessContexts) {
				rs.mDestroyed = true;
				rs.mMessageHandler = null;
			}
			sProcessContexts.clear();
		}
	}

	public void setMessageHandler(RSMessageHandler msg) {
		mMessageHandler = msg;
	}

	public RSMessageHandler getMessageHandler() {
		return mMessageHandler;
	}

	public static class RSMessageHandler implements Runnable {
		protected int[] mData;
		protected int mID;
		protected int mLength;

		public void run() {
		}
	}
}
