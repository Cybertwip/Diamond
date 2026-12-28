package android.os.ext;

import android.os.Build;
import android.os.SystemProperties;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;

/** A platform release and its separately installed extensions have independent versions. */
public final class SdkExtensions {
	public static final int AD_SERVICES = 1_000_000;
	private static final Map<Integer, Integer> versions;
	private static final Map<Integer, Integer> installed;

	static {
		Map<Integer, Integer> all = new HashMap<>();
		all.put(Build.VERSION_CODES.R, SystemProperties.getInt("build.version.extensions.r", 0));
		all.put(Build.VERSION_CODES.S, SystemProperties.getInt("build.version.extensions.s", 0));
		all.put(Build.VERSION_CODES.TIRAMISU, SystemProperties.getInt("build.version.extensions.t", 0));
		all.put(AD_SERVICES, SystemProperties.getInt("build.version.extensions.ad_services", 0));
		all.put(Build.VERSION_CODES.UPSIDE_DOWN_CAKE, SystemProperties.getInt("build.version.extensions.u", 0));
		all.put(Build.VERSION_CODES.VANILLA_ICE_CREAM, SystemProperties.getInt("build.version.extensions.v", 0));
		all.put(Build.VERSION_CODES.BAKLAVA, SystemProperties.getInt("build.version.extensions.b", 0));
		versions = Collections.unmodifiableMap(all);
		Map<Integer, Integer> active = new HashMap<>();
		for (Map.Entry<Integer, Integer> e : all.entrySet()) {
			int release = e.getKey() == AD_SERVICES ? Build.VERSION_CODES.TIRAMISU : e.getKey();
			if (release == Build.VERSION_CODES.R || release <= Build.VERSION.SDK_INT)
				active.put(e.getKey(), e.getValue());
		}
		installed = Collections.unmodifiableMap(active);
	}

	private SdkExtensions() {}

	public static int getExtensionVersion(int extension) {
		if (extension < Build.VERSION_CODES.R) throw new IllegalArgumentException("extension");
		return versions.getOrDefault(extension, 0);
	}

	public static Map<Integer, Integer> getAllExtensionVersions() {
		return installed;
	}
}
