package android.location;

import android.content.Context;
import com.android.internal.util.Preconditions;
import java.io.IOException;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Objects;

/* AOSP Geocoder (location/java/android/location/Geocoder.java) on a device with LocationManagerService but no
 * geocode provider (mGeocodeProvider == null, as isPresent() reports): reverseGeocode()/forwardGeocode() answer
 * callback.onError(null) from the system service. The deprecated blocking forms then get SynchronousGeocoder's
 * defaults: no error message, so an empty list; the listener forms get onError(null) on a binder thread. */
public class Geocoder {

	public interface GeocodeListener {
		void onGeocode(List<Address> addresses);

		default void onError(String errorMessage) {}
	}

	private final Context mContext;
	private final Locale mLocale;

	public static boolean isPresent() {
		return false;
	}

	public Geocoder(Context context) {
		this(context, Locale.getDefault());
	}

	public Geocoder(Context context, Locale locale) {
		mContext = Objects.requireNonNull(context);
		mLocale = Objects.requireNonNull(locale);
	}

	@Deprecated
	public List<Address> getFromLocation(double latitude, double longitude, int maxResults) throws IOException {
		checkReverseRequest(latitude, longitude);
		return Collections.emptyList();
	}

	public void getFromLocation(double latitude, double longitude, int maxResults, GeocodeListener listener) {
		checkReverseRequest(latitude, longitude);
		noProvider(listener);
	}

	@Deprecated
	public List<Address> getFromLocationName(String locationName, int maxResults) throws IOException {
		return getFromLocationName(locationName, maxResults, 0, 0, 0, 0);
	}

	public void getFromLocationName(String locationName, int maxResults, GeocodeListener listener) {
		getFromLocationName(locationName, maxResults, 0, 0, 0, 0, listener);
	}

	@Deprecated
	public List<Address> getFromLocationName(String locationName, int maxResults, double lowerLeftLatitude,
	                                         double lowerLeftLongitude, double upperRightLatitude,
	                                         double upperRightLongitude) throws IOException {
		checkForwardRequest(locationName, lowerLeftLatitude, lowerLeftLongitude, upperRightLatitude, upperRightLongitude);
		return Collections.emptyList();
	}

	public void getFromLocationName(String locationName, int maxResults, double lowerLeftLatitude,
	                                double lowerLeftLongitude, double upperRightLatitude,
	                                double upperRightLongitude, GeocodeListener listener) {
		checkForwardRequest(locationName, lowerLeftLatitude, lowerLeftLongitude, upperRightLatitude, upperRightLongitude);
		noProvider(listener);
	}

	/* ReverseGeocodeRequest and ForwardGeocodeRequest validate before contacting the provider.
	 * Both accept nonpositive result limits (clamped to one) and boxes crossing the date line. */
	private static void checkReverseRequest(double latitude, double longitude) {
		Preconditions.checkArgumentInRange(latitude, -90.0, 90.0, "latitude");
		Preconditions.checkArgumentInRange(longitude, -180.0, 180.0, "longitude");
	}

	private static void checkForwardRequest(String name, double south, double west, double north, double east) {
		Preconditions.checkArgument(name != null, "locationName must not be null");
		Preconditions.checkArgumentInRange(south, -90.0, 90.0, "lowerLeftLatitude");
		Preconditions.checkArgumentInRange(west, -180.0, 180.0, "lowerLeftLongitude");
		Preconditions.checkArgumentInRange(north, -90.0, 90.0, "upperRightLatitude");
		Preconditions.checkArgumentInRange(east, -180.0, 180.0, "upperRightLongitude");
	}

	private static void noProvider(GeocodeListener listener) {
		Objects.requireNonNull(listener);
		new Thread(() -> listener.onError(null)).start();
	}
}
