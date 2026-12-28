/*
 * Host test for the persist.sys.timezone lookup in SystemProperties. It needs the host's
 * /usr/share/zoneinfo (Europe/Zurich). Run with the runtime's dalvikvm, e.g. from the build dir:
 *   javac -source 8 -target 8 -bootclasspath $PREFIX/lib64/java/core-all_classes.jar \
 *     -cp src/api-impl/hax.jar:$PREFIX/lib64/java/core-junit_classes.jar -d t ../test/api-impl/android/os/SystemPropertiesTest.java
 *   dx --dex --output=t.jar t
 *   dalvikvm -Xbootclasspath/a:t.jar:api-impl.jar junit.textui.TestRunner android.os.SystemPropertiesTest
 * (junit is on the boot class path, so the test and api-impl.jar go there too)
 */
package android.os;

import junit.framework.TestCase;

public class SystemPropertiesTest extends TestCase {
	public void testSdkExtensionVersions() {
		java.util.Map<Integer, Integer> versions = android.os.ext.SdkExtensions.getAllExtensionVersions();
		assertTrue(versions.containsKey(Build.VERSION_CODES.R));
		assertEquals(Build.VERSION.SDK_INT >= 33, versions.containsKey(android.os.ext.SdkExtensions.AD_SERVICES));
		for (int release : versions.keySet())
			assertEquals(versions.get(release).intValue(), android.os.ext.SdkExtensions.getExtensionVersion(release));
		assertEquals(0, android.os.ext.SdkExtensions.getExtensionVersion(99999));
		try { android.os.ext.SdkExtensions.getExtensionVersion(29); fail(); }
		catch (IllegalArgumentException expected) {}
		try { versions.clear(); fail(); } catch (UnsupportedOperationException expected) {}
	}
	public void testRuntimeAbi() {
		assertEquals("armeabi-v7a", SystemProperties.abiForInstructionSet("arm"));
		assertEquals("arm64-v8a", SystemProperties.abiForInstructionSet("arm64"));
		assertEquals("x86", SystemProperties.abiForInstructionSet("x86"));
		assertEquals("x86_64", SystemProperties.abiForInstructionSet("x86_64"));
		dalvik.system.VMRuntime runtime = dalvik.system.VMRuntime.getRuntime();
		String abi = SystemProperties.abiForInstructionSet(runtime.vmInstructionSet());
		assertNotNull(abi);
		assertEquals(abi, SystemProperties.get("ro.product.cpu.abi"));
		assertEquals(abi, SystemProperties.get("ro.product.cpu.abilist").split(",")[0]);
		String bits = runtime.is64Bit() ? "64" : "32";
		assertEquals(abi, SystemProperties.get("ro.product.cpu.abilist" + bits).split(",")[0]);
		if (System.getProperty("ro.dalvik.vm.native.bridge") == null)
			assertEquals("", SystemProperties.get("ro.product.cpu.abilist" + (runtime.is64Bit() ? "32" : "64")));
	}

	public void testPropertyDefaults() {
		assertEquals("", SystemProperties.get("missing"));
		assertEquals("", SystemProperties.get("missing", null));
		assertEquals("fallback", SystemProperties.get("missing", "fallback"));
		assertEquals(42, SystemProperties.getInt("ro.build.type", 42));
		assertEquals(-8L, SystemProperties.getLong("missing", -8L));
		assertTrue(SystemProperties.getBoolean("ro.build.type", true));
	}

	public void testPropertyBooleans() {
		for (String value : new String[]{"1", "y", "yes", "on", "true"})
			assertTrue(SystemProperties.parseBoolean(value, false));
		for (String value : new String[]{"0", "n", "no", "off", "false"})
			assertFalse(SystemProperties.parseBoolean(value, true));
		assertTrue(SystemProperties.parseBoolean("NO", true));
		assertFalse(SystemProperties.parseBoolean("Yes", false));
	}

	public void testPropertyNumbers() {
		assertEquals(16L, SystemProperties.parseLong("0x10", -1));
		assertEquals(10L, SystemProperties.parseLong("010", -1));
		assertEquals(-17L, SystemProperties.parseLong("  -17", 0));
		for (String value : new String[]{"", "  ", "12 ", "0x-1", "7m", "9223372036854775808"})
			assertEquals(33L, SystemProperties.parseLong(value, 33));
	}

	public void testTzZoneId() {
		assertEquals("Europe/Zurich", SystemProperties.hostTimeZoneId("Europe/Zurich", null, null));
	}

	public void testTzColonPath() {
		assertEquals("Europe/Zurich", SystemProperties.hostTimeZoneId(":/usr/share/zoneinfo/Europe/Zurich", "Asia/Tokyo", null));
		assertEquals("Europe/Zurich", SystemProperties.hostTimeZoneId(":Europe/Zurich", null, null));
	}

	public void testTzPosixRuleIsNoId() {
		assertEquals("Asia/Tokyo", SystemProperties.hostTimeZoneId("CET-1CEST,M3.5.0,M10.5.0/3", null, "../usr/share/zoneinfo/Asia/Tokyo"));
		assertNull(SystemProperties.hostTimeZoneId("CET-1CEST", null, null));
	}

	public void testEtcTimezone() {
		assertEquals("Europe/Berlin", SystemProperties.hostTimeZoneId(null, "Europe/Berlin\n", "/usr/share/zoneinfo/Etc/UTC"));
		assertEquals("Europe/Berlin", SystemProperties.hostTimeZoneId("", "Europe/Berlin\n", null));
	}

	public void testEmptyEtcTimezoneFallsThrough() {
		assertEquals("America/New_York", SystemProperties.hostTimeZoneId(null, " \n", "/usr/share/zoneinfo/America/New_York"));
	}

	public void testLocaltimeSymlink() {
		assertEquals("Europe/Zurich", SystemProperties.hostTimeZoneId(null, null, "../usr/share/zoneinfo/Europe/Zurich"));
	}

	public void testNothingLeavesItToLibcore() {
		assertNull(SystemProperties.hostTimeZoneId(null, null, null));
	}

	private static String written(String content) throws java.io.IOException {
		java.io.File f = java.io.File.createTempFile("firmware", null);
		f.deleteOnExit();
		try (java.io.FileOutputStream out = new java.io.FileOutputStream(f)) {
			out.write(content.getBytes("UTF-8"));
		}
		return f.getPath();
	}

	public void testFirmwareNameDmiLine() throws Exception {
		assertEquals("HP ProDesk 600 G6 Small Form Factor PC", SystemProperties.firmwareName(written("HP ProDesk 600 G6 Small Form Factor PC\n")));
	}

	public void testFirmwareNameDeviceTreeNul() throws Exception {
		assertEquals("PINE64 PinePhone", SystemProperties.firmwareName(written("PINE64 PinePhone\0")));
	}

	public void testFirmwareNamePlaceholderAndMissing() throws Exception {
		assertNull(SystemProperties.firmwareName(written("To Be Filled By O.E.M.\n")));
		assertNull(SystemProperties.firmwareName(written("System Product Name\n")));
		assertNull(SystemProperties.firmwareName(written(" \n")));
		assertNull(SystemProperties.firmwareName("/nonexistent/sys_vendor"));
	}
}
