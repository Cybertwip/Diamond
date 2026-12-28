package android.os;

import android.system.ErrnoException;
import android.system.Os;
import dalvik.system.VMRuntime;
import java.io.File;
import java.io.IOException;
import java.util.Properties;
import libcore.io.IoUtils;

public class SystemProperties {
	private static final Properties properties = new Properties();
	/* fillers of board makers for fields they leave unset (before the static block, which uses it) */
	private static final java.util.Set<String> DMI_PLACEHOLDERS = new java.util.HashSet<>(java.util.Arrays.asList(
		"to be filled by o.e.m.", "system manufacturer", "system product name", "default string", "not specified",
		"not applicable", "o.e.m.", "none"));

	static {
		String SDK_INT_str = System.getProperty("Build.VERSION.SDK_INT");
		if (SDK_INT_str == null)
			SDK_INT_str = "" + Build.VERSION_CODES.GINGERBREAD;
		properties.put("ro.build.version.sdk", SDK_INT_str);
		// a release build, like a device ATL stands in for: AOSP's ro.build.version.codename is "REL"
		properties.put("ro.build.version.codename", "REL");
		properties.put("ro.product.brand", "google");
		properties.put("ro.build.tags", "release-keys");
		properties.put("ro.build.type", "user");
		// A 32-bit ART process can run on a 64-bit kernel. Match the namespace that
		// actually loads the APK's native libraries, including any configured bridge.
		String abi = abiForInstructionSet(VMRuntime.getRuntime().vmInstructionSet());
		String nativeBridge = System.getProperty("ro.dalvik.vm.native.bridge");
		if (nativeBridge != null)
			properties.put("ro.dalvik.vm.native.bridge", nativeBridge);
		String abiList = nativeBridge == null ? abi : System.getProperty("ro.product.cpu.abilist", abi);
		if (abiList != null && !abiList.isEmpty()) {
			properties.put("ro.product.cpu.abilist", abiList);
			StringBuilder abi32 = new StringBuilder(), abi64 = new StringBuilder();
			for (String item : abiList.split(",")) {
				StringBuilder list = VMRuntime.is64BitAbi(item) ? abi64 : abi32;
				if (list.length() != 0)
					list.append(',');
				list.append(item);
			}
			if (abi != null)
				properties.put("ro.product.cpu.abi", abi);
			if (abi32.length() != 0)
				properties.put("ro.product.cpu.abilist32", abi32.toString());
			if (abi64.length() != 0)
				properties.put("ro.product.cpu.abilist64", abi64.toString());
		}
		for (String key : new String[]{"dalvik.vm.heapgrowthlimit", "dalvik.vm.heapsize", "ro.config.low_ram",
		        "qemu.sf.lcd_density", "ro.sf.lcd_density", "persist.security.efs.enabled"}) {
			String value = System.getProperty(key);
			if (value != null)
				properties.put(key, value);
		}
		// a phone names itself (ro.product.manufacturer/model, set by the vendor); the device ATL runs on is
		// this computer: its firmware names it (DMI, else the device tree); unnamed stays "unknown" as in AOSP
		putIfNamed("ro.product.manufacturer", "/sys/class/dmi/id/sys_vendor", "/sys/class/dmi/id/board_vendor");
		putIfNamed("ro.product.model", "/sys/class/dmi/id/product_name", "/sys/class/dmi/id/board_name",
		           "/sys/firmware/devicetree/base/model");
		// on Android the time zone service keeps persist.sys.timezone; here it follows the host
		String timezone = hostTimeZoneId();
		if (timezone != null)
			properties.put("persist.sys.timezone", timezone);
	}

	/** Publishes a property to native code (libc_bio's __system_property_get() and android_get_device_api_level()). */
	static native void publishToNative(String name, String value);

	static void publishRuntimeProperties() {
		for (String key : new String[]{"ro.product.cpu.abi", "ro.product.cpu.abilist", "ro.product.cpu.abilist32",
				"ro.product.cpu.abilist64", "dalvik.vm.heapgrowthlimit", "dalvik.vm.heapsize", "ro.config.low_ram"}) {
			String value = properties.getProperty(key);
			if (value != null)
				publishToNative(key, value);
		}
	}

	static String abiForInstructionSet(String isa) {
		switch (isa) {
			case "arm": case "thumb2": return "armeabi-v7a";
			case "arm64": return "arm64-v8a";
			case "x86": case "x86_64": return isa;
			default: return null;
		}
	}

	private static void putIfNamed(String property, String... files) {
		for (String file : files) {
			String name = firmwareName(file);
			if (name != null) {
				properties.put(property, name);
				return;
			}
		}
	}

	static String firmwareName(String file) {
		String name;
		try {
			name = IoUtils.readFileAsString(file);
		} catch (IOException e) {
			return null;
		}
		name = name.trim(); // also drops the NUL that ends device tree strings
		return name.isEmpty() || DMI_PLACEHOLDERS.contains(name.toLowerCase(java.util.Locale.ROOT)) ? null : name;
	}

	private static String hostTimeZoneId() {
		String etcTimezone = null;
		try {
			etcTimezone = IoUtils.readFileAsString("/etc/timezone");
		} catch (IOException e) {
		}
		String localtimeLink = null;
		try {
			localtimeLink = Os.readlink("/etc/localtime");
		} catch (ErrnoException e) { // missing, or a copy instead of a symlink: leave it to libcore
		}
		return hostTimeZoneId(System.getenv("TZ"), etcTimezone, localtimeLink);
	}

	/* the host's zone id, found like glibc does: TZ when it names a zone file (":Area/City", "Area/City"
	 * or a zoneinfo path; POSIX rules such as "CET-1CEST" name no zone), else /etc/timezone (Debian),
	 * else the zoneinfo/Area/City target of the /etc/localtime symlink; null leaves it to libcore */
	static String hostTimeZoneId(String tz, String etcTimezone, String localtimeLink) {
		String id = zoneIdOf(tz);
		if (id != null && new File(ZONEINFO_DIR, id).isFile())
			return id;
		if (etcTimezone != null && !etcTimezone.trim().isEmpty())
			return etcTimezone.trim();
		return zoneIdOf(localtimeLink);
	}

	private static final String ZONEINFO_DIR = "/usr/share/zoneinfo";

	private static String zoneIdOf(String path) {
		if (path == null)
			return null;
		if (path.startsWith(":"))
			path = path.substring(1);
		int i = path.indexOf("zoneinfo/");
		if (i >= 0)
			path = path.substring(i + "zoneinfo/".length());
		return path.isEmpty() ? null : path;
	}

	public static String get(String prop) {
		return get(prop, "");
	}

	public static String get(String prop, String def) {
		String value = properties.getProperty(prop);
		return value == null || value.isEmpty() ? (def == null ? "" : def) : value;
	}

	public static boolean getBoolean(String prop, boolean def) {
		return parseBoolean(get(prop), def);
	}

	static boolean parseBoolean(String value, boolean def) {
		switch (value) {
			case "1": case "y": case "yes": case "on": case "true": return true;
			case "0": case "n": case "no": case "off": case "false": return false;
			default: return def;
		}
	}

	public static int getInt(String prop, int def) {
		long value = getLong(prop, def);
		return value < Integer.MIN_VALUE || value > Integer.MAX_VALUE ? def : (int)value;
	}

	public static long getLong(String prop, long def) {
		return parseLong(get(prop), def);
	}

	static long parseLong(String value, long def) {
		int start = 0;
		while (start < value.length() && " \t\n\r\f\013".indexOf(value.charAt(start)) >= 0)
			start++;
		if (start == value.length())
			return def;
		boolean hex = value.startsWith("0x", start) || value.startsWith("0X", start);
		if (hex) {
			start += 2;
			if (start == value.length() || value.charAt(start) == '-' || value.charAt(start) == '+')
				return def;
		}
		try {
			return Long.parseLong(value.substring(start), hex ? 16 : 10);
		} catch (NumberFormatException ignored) {
			return def;
		}
	}
}
