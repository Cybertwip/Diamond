// SPDX-License-Identifier: GPL-3.0-only
package android.renderscript;

import android.content.ContextWrapper;
import android.content.pm.ApplicationInfo;
import junit.framework.TestCase;

public class ContextLifecycleTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
	}

	@Override protected void tearDown() {
		RenderScript.releaseAllContexts();
	}

	public void testProcessContextLifetime() {
		ContextWrapper app = new ContextWrapper(null) {
			@Override public ApplicationInfo getApplicationInfo() {
				ApplicationInfo info = new ApplicationInfo();
				info.targetSdkVersion = 23;
				return info;
			}
		};
		RenderScript shared = RenderScript.create(app);
		assertSame(shared, RenderScript.create(app, 23));
		assertNotSame(shared, RenderScript.create(app, 24));
		assertNotSame(shared, RenderScript.create(app, RenderScript.ContextType.DEBUG));
		assertNotSame(shared, RenderScript.create(app, RenderScript.ContextType.NORMAL, RenderScript.CREATE_FLAG_LOW_POWER));
		try { RenderScript.create(app, RenderScript.ContextType.NORMAL, 1); fail(); }
		catch (RSIllegalArgumentException expected) {}
		shared.destroy();
		Allocation buffer = Allocation.createTyped(shared, new Type.Builder(shared, Element.U8(shared)).setX(2).create());
		buffer.copyFrom(new byte[2]);
		RenderScript.releaseAllContexts();
		RenderScript.releaseAllContexts();
		try { buffer.copyFrom(new byte[2]); fail(); } catch (RSInvalidStateException expected) {}
		try { Element.U8(shared); fail(); } catch (RSInvalidStateException expected) {}
		assertNotSame(shared, RenderScript.create(app));
	}

	public void testPrivateContexts() {
		RenderScript old = RenderScript.create(null, 22);
		RenderScript other = RenderScript.create(null, 22);
		RenderScript multi = RenderScript.createMultiContext(null, RenderScript.ContextType.NORMAL, 0, 36);
		assertNotSame(old, other);
		RenderScript.releaseAllContexts();
		for (RenderScript rs : new RenderScript[] {old, other, multi}) {
			assertEquals(1, Element.U8(rs).getBytesSize());
			rs.destroy();
			try { Element.U8(rs); fail(); } catch (RSInvalidStateException expected) {}
		}
	}
}
