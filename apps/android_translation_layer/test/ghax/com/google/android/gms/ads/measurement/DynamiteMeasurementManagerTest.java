// SPDX-License-Identifier: GPL-3.0-only
package com.google.android.gms.ads.measurement;

import android.os.IBinder;
import android.os.Parcel;
import junit.framework.TestCase;

public class DynamiteMeasurementManagerTest extends TestCase {
	public void testLocalBinderContract() throws Exception {
		IBinder binder = new DynamiteMeasurementManager();
		assertTrue(binder.isBinderAlive());
		assertTrue(binder.pingBinder());
		assertNull(binder.queryLocalInterface(binder.getInterfaceDescriptor()));
		Parcel data = Parcel.obtain();
		Parcel reply = Parcel.obtain();
		try {
			assertTrue(binder.transact(IBinder.INTERFACE_TRANSACTION, data, reply, 0));
			assertEquals("com.google.android.gms.ads.measurement.IMeasurementManager", reply.readString());
			assertTrue(binder.transact(IBinder.FIRST_CALL_TRANSACTION, data, null, IBinder.FLAG_ONEWAY));
			assertFalse(binder.transact(0, data, null, 0));
		} finally {
			data.recycle();
			reply.recycle();
		}
	}
}
