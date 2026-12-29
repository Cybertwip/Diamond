// SPDX-License-Identifier: GPL-3.0-only
package com.android.server.location.provider;

import android.location.Location;
import android.location.LocationRequest;
import com.android.internal.location.geometry.S2CellIdUtils;
import com.android.server.location.LocationManagerService;
import java.util.ArrayList;
import junit.framework.TestCase;

public class LocationContractsTest extends TestCase {
	public void testAllSixS2FaceTransforms() {
		double[][] points = {{12, 21}, {10, 96}, {78, 54}, {12, -165}, {9, -72}, {-70, 31}};
		for (int face = 0; face < points.length; face++) {
			double[] point = points[face];
			long id = S2CellIdUtils.fromLatLngDegrees(point[0], point[1]);
			assertEquals(face, S2CellIdUtils.getFace(id));
			double[] center = S2CellIdUtils.toLatLngDegrees(id, new double[2]);
			assertEquals(point[0], center[0], 1e-5);
			assertEquals(point[1], center[1], 1e-5);
		}
	}

	public void testOneShotOnlyDeliversLocations() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		LocationProviderManager manager = new LocationProviderManager(null, "test", null, null);
		ArrayList<Location> events = new ArrayList<>();
		ArrayList<Runnable> ops = new ArrayList<>();
		LocationProviderManager.Registration registration = manager.new GetCurrentLocationListenerRegistration(
		    events::add, new LocationRequest.Builder(1000).build(), LocationManagerService.PERMISSION_FINE);
		registration.flush(7, ops);
		registration.onProviderEnabledChanged(false, ops);
		registration.onProviderEnabledChanged(true, ops);
		assertTrue(ops.isEmpty());
		assertTrue(events.isEmpty());
		registration.onExpired(ops);
		assertEquals(1, ops.size());
		ops.get(0).run();
		assertEquals(1, events.size());
		assertNull(events.get(0));
	}
}
