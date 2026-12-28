// SPDX-License-Identifier: GPL-3.0-only
package android.location;

import android.content.ContextWrapper;
import android.os.Looper;
import android.os.Parcel;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import junit.framework.TestCase;

public class LocationFallbackTest extends TestCase {
	private Geocoder geocoder;

	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
		geocoder = new Geocoder(new ContextWrapper(null));
	}

	private interface Request { void send() throws Exception; }

	public void testLegacyGeocoderParamsParcel() {
		GeocoderParams params = new GeocoderParams(42, "test.geo", "search", Locale.CANADA_FRENCH);
		assertEquals(0, params.describeContents());
		Parcel parcel = Parcel.obtain();
		try {
			params.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			GeocoderParams copy = GeocoderParams.CREATOR.createFromParcel(parcel);
			assertEquals(42, copy.getClientUid());
			assertEquals("test.geo", copy.getClientPackage());
			assertEquals("search", copy.getClientAttributionTag());
			assertEquals(Locale.CANADA_FRENCH, copy.getLocale());
			assertEquals(0, parcel.dataAvail());
		} finally {
			parcel.recycle();
		}
	}

	private static void invalid(Request request) throws Exception {
		try {
			request.send();
			fail("invalid geocode request accepted");
		} catch (IllegalArgumentException expected) {}
	}

	public void testGeocodeBoundsBeforeProviderLookup() throws Exception {
		assertFalse(Geocoder.isPresent());
		assertTrue(geocoder.getFromLocation(-90, 180, 0).isEmpty());
		assertTrue(geocoder.getFromLocationName("", -1).isEmpty());
		assertTrue(geocoder.getFromLocationName("date line", 2, -90, 179, 90, -179).isEmpty());
		invalid(() -> geocoder.getFromLocation(90.1, 0, 1));
		invalid(() -> geocoder.getFromLocation(0, Double.NaN, 1));
		invalid(() -> geocoder.getFromLocationName(null, 1));
		invalid(() -> geocoder.getFromLocationName("x", 1, -91, 0, 0, 0));
		invalid(() -> geocoder.getFromLocationName("x", 1, 0, -181, 0, 0));
		invalid(() -> geocoder.getFromLocationName("x", 1, 0, 0, Double.NaN, 0));
		invalid(() -> geocoder.getFromLocationName("x", 1, 0, 0, 0, Double.POSITIVE_INFINITY));
	}

	public void testAsyncGeocodeErrors() throws Exception {
		CountDownLatch done = new CountDownLatch(3);
		AtomicInteger errors = new AtomicInteger();
		Thread caller = Thread.currentThread();
		Geocoder.GeocodeListener listener = new Geocoder.GeocodeListener() {
			@Override public void onGeocode(List<Address> results) { done.countDown(); }
			@Override public void onError(String message) {
				if (message == null && Thread.currentThread() != caller) errors.incrementAndGet();
				done.countDown();
			}
		};
		invalid(() -> geocoder.getFromLocation(Double.NaN, 0, 1, listener));
		invalid(() -> geocoder.getFromLocationName(null, 1, listener));
		invalid(() -> geocoder.getFromLocationName("x", 1, 0, 0, 0, 181, listener));
		geocoder.getFromLocation(0, -180, 1, listener);
		geocoder.getFromLocationName("x", 1, listener);
		geocoder.getFromLocationName("x", 1, -90, -180, 90, 180, listener);
		assertTrue(done.await(5, TimeUnit.SECONDS));
		assertEquals(3, errors.get());
	}

	public void testMissingGnssHardware() {
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		LocationManager manager = new LocationManager(null);
		assertEquals(0, manager.getGnssYearOfHardware());
		assertEquals("", manager.getGnssHardwareModelName());
		assertNull(manager.getGnssAntennaInfos());
		Executor unexpected = command -> fail("GNSS event without a provider");
		GnssStatus.Callback status = new GnssStatus.Callback() {};
		OnNmeaMessageListener nmea = (message, timestamp) -> fail();
		GnssMeasurementsEvent.Callback measurements = new GnssMeasurementsEvent.Callback() {};
		GnssAntennaInfo.Listener antenna = info -> fail();
		GnssNavigationMessage.Callback navigation = new GnssNavigationMessage.Callback() {};
		assertTrue(manager.registerGnssStatusCallback(unexpected, status));
		assertTrue(manager.addNmeaListener(unexpected, nmea));
		assertTrue(manager.registerGnssMeasurementsCallback(unexpected, measurements));
		assertTrue(manager.registerAntennaInfoListener(unexpected, antenna));
		assertTrue(manager.registerGnssNavigationMessageCallback(unexpected, navigation));
		for (int i = 0; i < 2; i++) {
			manager.unregisterGnssStatusCallback(status);
			manager.removeNmeaListener(nmea);
			manager.unregisterGnssMeasurementsCallback(measurements);
			manager.unregisterAntennaInfoListener(antenna);
			manager.unregisterGnssNavigationMessageCallback(navigation);
		}
	}
}
