// SPDX-License-Identifier: GPL-3.0-only
package android.os;

import android.security.advancedprotection.AdvancedProtectionManager;
import android.system.SystemCleaner;
import android.util.ArraySet;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.concurrent.atomic.AtomicInteger;
import junit.framework.TestCase;

public class RuntimeDefaultsTest extends TestCase {
	public void testEmptyParcelable() {
		Parcelable marker = new Parcelable() {};
		Parcel out = Parcel.obtain();
		try {
			out.writeInt(17);
			int start = out.dataPosition();
			assertEquals(0, marker.describeContents());
			marker.writeToParcel(out, 0);
			assertEquals(start, out.dataPosition());
		} finally {
			out.recycle();
		}
	}

	public void testSharedCleaner() {
		assertSame(SystemCleaner.cleaner(), SystemCleaner.cleaner());
		AtomicInteger runs = new AtomicInteger();
		java.lang.ref.Cleaner.Cleanable cleanup = SystemCleaner.cleaner().register(this, runs::incrementAndGet);
		cleanup.clean();
		cleanup.clean();
		assertEquals(1, runs.get());
	}

	public void testAdvancedProtection() {
		AdvancedProtectionManager manager = new AdvancedProtectionManager();
		AdvancedProtectionManager.Callback callback = enabled -> fail();
		manager.registerAdvancedProtectionCallback(Runnable::run, callback);
		assertFalse(manager.isAdvancedProtectionEnabled());
		manager.unregisterAdvancedProtectionCallback(callback);
	}

	public void testNoMapView() throws Exception {
		ArraySet<String> set = new ArraySet<>();
		set.add("one");
		Method get = ArraySet.class.getDeclaredMethod("getCollection");
		get.setAccessible(true);
		Object collection = get.invoke(set);
		Class<?> type = collection.getClass();
		for (Method operation : new Method[] {type.getDeclaredMethod("colGetMap"),
		        type.getDeclaredMethod("colSetValue", int.class, Object.class)}) {
			operation.setAccessible(true);
			try {
				if (operation.getParameterTypes().length == 0) operation.invoke(collection);
				else operation.invoke(collection, 0, "two");
				fail();
			} catch (InvocationTargetException expected) {
				assertTrue(expected.getCause() instanceof UnsupportedOperationException);
			}
		}
		assertEquals("one", set.iterator().next());
	}
}
