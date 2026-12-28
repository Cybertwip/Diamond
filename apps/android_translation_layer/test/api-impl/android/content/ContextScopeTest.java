// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.Manifest;
import android.app.ActivityThread;
import android.content.pm.PackageManager;
import android.os.Parcel;
import android.os.Process;
import java.util.HashSet;
import java.util.Set;
import junit.framework.TestCase;

public class ContextScopeTest extends TestCase {
	private Context app;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null)
			System.load(library);
		app = ActivityThread.currentApplication();
	}

	public void testRenouncedPermissionAndAttributionAreLocalToContext() {
		Set<String> permissions = new HashSet<>();
		permissions.add(Manifest.permission.READ_PHONE_STATE);
		ContextParams params = new ContextParams.Builder().setRenouncedPermissions(permissions)
		    .setAttributionTag("input").setShouldRegisterAttributionSource(true).build();
		permissions.clear();
		Context child = app.createContext(params).createAttributionContext("output");
		assertEquals("output", child.getAttributionTag());
		assertTrue(child.getParams().shouldRegisterAttributionSource());
		assertEquals(PackageManager.PERMISSION_DENIED, child.checkSelfPermission(Manifest.permission.READ_PHONE_STATE));
		assertEquals(PackageManager.PERMISSION_GRANTED, app.checkSelfPermission(Manifest.permission.READ_PHONE_STATE));
		assertNotSame(app.getSystemService(Context.TELEPHONY_SERVICE), child.getSystemService(Context.TELEPHONY_SERVICE));
		assertSame(child.getSystemService(Context.TELEPHONY_SERVICE), child.getSystemService(Context.TELEPHONY_SERVICE));
		Context storage = child.createDeviceProtectedStorageContext();
		assertTrue(storage.isDeviceProtectedStorage());
		assertFalse(storage.isCredentialProtectedStorage());
		assertEquals("output", storage.getAttributionTag());
		assertEquals(PackageManager.PERMISSION_DENIED, storage.checkSelfPermission(Manifest.permission.READ_PHONE_STATE));
		assertTrue(storage.createCredentialProtectedStorageContext().isCredentialProtectedStorage());
	}

	public void testAttributionChainAndParcel() {
		AttributionSource origin = app.createAttributionContext("origin").getAttributionSource();
		Context next = app.createContext(new ContextParams.Builder().setNextAttributionSource(origin).build());
		AttributionSource source = next.createAttributionContext("next").getAttributionSource();
		assertEquals(Process.myUid(), source.getUid());
		assertEquals(app.getPackageName(), source.getPackageName());
		assertEquals("next", source.getAttributionTag());
		assertEquals(origin, source.getNext());
		Parcel parcel = Parcel.obtain();
		try {
			source.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			assertEquals(source, AttributionSource.CREATOR.createFromParcel(parcel));
		} finally {
			parcel.recycle();
		}
	}

	public void testSingleDeviceContext() {
		Context parent = app.createAttributionContext("display");
		Context display = parent.createDeviceContext(Context.DEVICE_ID_DEFAULT);
		assertEquals(Context.DEVICE_ID_DEFAULT, display.getDeviceId());
		assertEquals("display", display.getAttributionTag());
		try {
			parent.createDeviceContext(Context.DEVICE_ID_INVALID);
			fail("Unknown device accepted");
		} catch (IllegalArgumentException expected) {}
	}
}
