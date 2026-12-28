package com.android.server.wifi;

import android.atl.annotation.Export;
import android.net.DhcpInfo;
import android.net.wifi.ScanResult;
import android.net.wifi.SupplicantState;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiSsid;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.io.FileInputStream;
import java.io.IOException;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/*
 * ATL's Wi-Fi hardware: the desktop's NetworkManager on the system bus (org.freedesktop.NetworkManager, in a Flatpak
 * it needs --system-talk-name for it). It takes the place of AOSP's wificond/WifiScanner below ScanRequestProxy and of
 * ClientModeImpl's WifiInfo. On Diamond the dashboard owns wpa_supplicant and shares a read-only radio record.
 *
 * NetworkManager gives what wpa_supplicant reports, a little reduced: the signal only as quality in percent
 * (nm_wifi_utils_level_to_quality(): -100..-40 dBm linearly to 0..100 %, converted back here), the security as flags
 * without the order of the elements, no information elements.
 */
public final class NetworkManagerWifi {

	/* NetworkManager's nm-dbus-interface.h (1.58) */
	private static final int NM_802_11_AP_FLAGS_PRIVACY = 0x1;
	private static final int NM_802_11_AP_FLAGS_WPS = 0x2;
	private static final int NM_802_11_AP_SEC_PAIR_TKIP = 0x4;
	private static final int NM_802_11_AP_SEC_PAIR_CCMP = 0x8;
	private static final int NM_802_11_AP_SEC_KEY_MGMT_PSK = 0x100;
	private static final int NM_802_11_AP_SEC_KEY_MGMT_802_1X = 0x200;
	private static final int NM_802_11_AP_SEC_KEY_MGMT_SAE = 0x400;
	private static final int NM_802_11_AP_SEC_KEY_MGMT_OWE = 0x800;
	private static final int NM_802_11_AP_SEC_KEY_MGMT_OWE_TM = 0x1000;
	private static final int NM_802_11_AP_SEC_KEY_MGMT_EAP_SUITE_B_192 = 0x2000;
	private static final int NM_802_11_MODE_ADHOC = 1;
	private static final int NM_802_11_MODE_INFRA = 2;
	public static final int NM_WIFI_DEVICE_CAP_CIPHER_WEP40 = 1;
	public static final int NM_WIFI_DEVICE_CAP_CIPHER_WEP104 = 2;
	public static final int NM_WIFI_DEVICE_CAP_WPA = 0x10;
	public static final int NM_WIFI_DEVICE_CAP_FREQ_VALID = 0x100;
	public static final int NM_WIFI_DEVICE_CAP_FREQ_2GHZ = 0x200;
	public static final int NM_WIFI_DEVICE_CAP_FREQ_5GHZ = 0x400;
	public static final int NM_WIFI_DEVICE_CAP_FREQ_6GHZ = 0x800;
	public static final int NM_DEVICE_STATE_DISCONNECTED = 30;
	private static final int NM_DEVICE_STATE_PREPARE = 40;
	private static final int NM_DEVICE_STATE_NEED_AUTH = 60;
	private static final int NM_DEVICE_STATE_IP_CONFIG = 70;
	private static final int NM_DEVICE_STATE_ACTIVATED = 100;
	private static final int NM_METERED_YES = 1;
	private static final int NM_METERED_GUESS_YES = 3;

	/* the values of nativeGetDevice() */
	public static final int DEVICE_WIRELESS_ENABLED = 0;
	public static final int DEVICE_STATE = 1;
	public static final int DEVICE_CAPABILITIES = 2;
	private static final int DEVICE_BITRATE = 3;
	private static final int DEVICE_METERED = 4;
	private static final int DEVICE_IPV4 = 5;
	private static final int DEVICE_COUNT = 6;

	/* the values of an access point record */
	private static final int AP_STRENGTH = 0;
	private static final int AP_FREQUENCY = 1;
	private static final int AP_FLAGS = 2;
	private static final int AP_WPA_FLAGS = 3;
	private static final int AP_RSN_FLAGS = 4;
	private static final int AP_MODE = 5;
	private static final int AP_LAST_SEEN = 6;
	private static final int AP_BANDWIDTH = 7;

	private static Boolean present;
	private static final boolean DIAMOND = "1".equals(System.getenv("DIAMOND_APK_ENVIRONMENT"));
	private static final String RADIO = "/tmp/diamond-alerts/wifi";
	private static final int RADIO_STATE = DEVICE_COUNT;
	private static final int RADIO_FREQUENCY = RADIO_STATE + 1;
	private static final int RADIO_RSSI = RADIO_STATE + 2;
	private static final int RADIO_STANDARD = RADIO_STATE + 3;
	private static final int RADIO_SECURITY = RADIO_STATE + 4;
	private static final int RADIO_PREFIX = RADIO_STATE + 5;
	private static final int RADIO_COUNT = RADIO_STATE + 6;
	private static final SupplicantState[] PHASES = {
		SupplicantState.INTERFACE_DISABLED, SupplicantState.DISCONNECTED, SupplicantState.SCANNING,
		SupplicantState.ASSOCIATING, SupplicantState.ASSOCIATED, SupplicantState.FOUR_WAY_HANDSHAKE,
		SupplicantState.GROUP_HANDSHAKE, SupplicantState.COMPLETED
	};
	private static long refreshAt;
	private static int[] radio;

	private NetworkManagerWifi() {}

	/** whether NetworkManager runs and has a Wi-Fi device (AOSP: FEATURE_WIFI) */
	public static synchronized boolean isPresent() {
		if (present == null)
			present = (!DIAMOND || new File("/run/dbus/system_bus_socket").exists()) && nativeInit();
		return present;
	}

	/** the device's values (DEVICE_*), all 0 when it went away */
	public static int[] getDevice() {
		if (usesDashboard())
			return getRadio().clone();
		int[] values = isPresent() ? nativeGetDevice() : null;
		return values != null && values.length == DEVICE_COUNT ? values : new int[DEVICE_COUNT];
	}

	static boolean usesDashboard() { return DIAMOND && !isPresent(); }

	/* Capability probes do not need an entire WifiInfo or an address object.
	 * Return only the requested scalar from the immutable dashboard snapshot. */
	public static int getActiveFrequency() {
		return usesDashboard() ? getRadio()[RADIO_FREQUENCY] : getConnectionInfo(getDevice()).getFrequency();
	}

	public static int getActiveStandard() {
		return usesDashboard() ? getRadio()[RADIO_STANDARD] : getConnectionInfo(getDevice()).getWifiStandard();
	}

	public static int getActiveSecurityType() {
		return usesDashboard() ? getRadio()[RADIO_SECURITY] : getConnectionInfo(getDevice()).getCurrentSecurityType();
	}

	// See dashboard wifi.rs. The root-owned, read-only record never contains an
	// SSID, BSSID, MAC or IP address. Only inspect wlan0 for a local address.
	private static synchronized int[] getRadio() {
		long now = android.os.SystemClock.elapsedRealtime();
		if (radio != null && now < refreshAt)
			return radio;
		boolean enabled = false;
		int ipv4 = 0;
		int prefix = 0;
		try {
			NetworkInterface wifi = NetworkInterface.getByName("wlan0");
			if (wifi != null && wifi.isUp()) {
				enabled = true;
				for (InterfaceAddress binding : wifi.getInterfaceAddresses()) {
					InetAddress address = binding.getAddress();
					if (address instanceof Inet4Address && !address.isLinkLocalAddress() && !address.isLoopbackAddress()) {
						ipv4 = com.android.net.module.util.Inet4AddressUtils.inet4AddressToIntHTH((Inet4Address)address);
						prefix = binding.getNetworkPrefixLength();
						break;
					}
				}
			}
		} catch (IOException | SecurityException ignored) {
		}
		radio = parseRadio(readRadio(), enabled, ipv4);
		radio[RADIO_PREFIX] = prefix;
		refreshAt = now + 500;
		return radio;
	}

	public static DhcpInfo getDhcpInfo() {
		DhcpInfo info = new DhcpInfo();
		if (!usesDashboard()) {
			info.ipAddress = getConnectionInfo(getDevice()).getIpAddress();
			return info;
		}
		int[] link = getRadio();
		if (link[DEVICE_IPV4] == 0) return info;
		info.ipAddress = Integer.reverseBytes(link[DEVICE_IPV4]);
		info.netmask = prefixToDhcpMask(link[RADIO_PREFIX]);
		try (BufferedReader routes = new BufferedReader(new FileReader("/proc/net/route"))) {
			info.gateway = wlanGateway(routes);
		} catch (IOException | SecurityException ignored) {}
		return info;
	}

	static int prefixToDhcpMask(int prefix) {
		return prefix > 0 && prefix <= 32 ? Integer.reverseBytes(-1 << (32 - prefix)) : 0;
	}

	/* Linux on little-endian Diamond boards reports /proc/net/route in the
	 * same byte order as DhcpInfo. Ethernet may own a lower-metric default. */
	static int wlanGateway(BufferedReader routes) throws IOException {
		long best = Long.MAX_VALUE;
		int gateway = 0;
		for (String line; (line = routes.readLine()) != null;) {
			if (!line.startsWith("wlan0")) continue;
			String[] fields = line.split("\\s+");
			if (fields.length < 8 || !"wlan0".equals(fields[0]) || !"00000000".equals(fields[1])
			    || !"00000000".equals(fields[7]) || fields[2].length() != 8) continue;
			try {
				int flags = Integer.parseInt(fields[3], 16);
				if ((flags & 0x203) != 3) continue; // RTF_UP | RTF_GATEWAY, not RTF_REJECT
				long metric = Long.parseLong(fields[6]);
				int addr = Integer.parseUnsignedInt(fields[2], 16);
				if (metric >= 0 && metric < best && addr != 0) {
					best = metric;
					gateway = addr;
				}
			} catch (NumberFormatException ignored) {}
		}
		return gateway;
	}

	private static String readRadio() {
		try {
			android.system.StructStat stat = android.system.Os.lstat(RADIO);
			if (stat.st_uid != 0 || !android.system.OsConstants.S_ISREG(stat.st_mode)
					|| stat.st_size <= 0 || stat.st_size > 64
					|| Math.abs(System.currentTimeMillis() / 1000 - stat.st_mtime) > 8)
				return null;
			try (FileInputStream in = new FileInputStream(RADIO)) {
				byte[] buf = new byte[65];
				int count = in.read(buf);
				if (count > 0 && count <= 64 && buf[count - 1] == '\n')
					return new String(buf, 0, count - 1, StandardCharsets.US_ASCII);
			}
		} catch (android.system.ErrnoException | IOException | SecurityException ignored) {
		}
		return null;
	}

	static int[] parseRadio(String record, boolean enabled, int ipv4) {
		int[] out = new int[RADIO_COUNT];
		int state = !enabled ? 0 : ipv4 == 0 ? 1 : 7;
		out[RADIO_RSSI] = WifiInfo.INVALID_RSSI;
		out[RADIO_SECURITY] = WifiInfo.SECURITY_TYPE_UNKNOWN;
		if (record != null) {
			String[] fields = record.split(" ");
			if (fields.length == 7 && "1".equals(fields[0])) {
				try {
					int phase = Integer.parseInt(fields[1]);
					int freq = Integer.parseInt(fields[2]);
					int rssi = Integer.parseInt(fields[3]);
					int rate = Integer.parseInt(fields[4]);
					int generation = Integer.parseInt(fields[5]);
					int security = Integer.parseInt(fields[6]);
					if (phase >= 0 && phase < PHASES.length)
						state = phase;
					if (phase == 7) {
						int band = ScanResult.is24GHz(freq) ? NM_WIFI_DEVICE_CAP_FREQ_2GHZ
								: ScanResult.is5GHz(freq) ? NM_WIFI_DEVICE_CAP_FREQ_5GHZ
								: ScanResult.is6GHz(freq) ? NM_WIFI_DEVICE_CAP_FREQ_6GHZ : 0;
						if (band != 0)
							out[DEVICE_CAPABILITIES] = NM_WIFI_DEVICE_CAP_FREQ_VALID | band;
						if (band != 0 || ScanResult.is60GHz(freq))
							out[RADIO_FREQUENCY] = freq;
						if (rssi > -127 && rssi < 0)
							out[RADIO_RSSI] = rssi;
						if (rate > 0 && rate <= 65535)
							out[DEVICE_BITRATE] = rate * 1000;
						if (generation >= 4 && generation <= 7)
							out[RADIO_STANDARD] = generation == 7 ? ScanResult.WIFI_STANDARD_11BE : generation;
						if (security >= WifiInfo.SECURITY_TYPE_OPEN && security <= WifiInfo.SECURITY_TYPE_DPP)
							out[RADIO_SECURITY] = security;
					}
				} catch (NumberFormatException ignored) {
				}
			}
		}
		out[RADIO_STATE] = state;
		out[DEVICE_WIRELESS_ENABLED] = state == 0 ? 0 : 1;
		out[DEVICE_STATE] = state == 0 ? 0 : state < 3 ? NM_DEVICE_STATE_DISCONNECTED :
				state < 5 ? NM_DEVICE_STATE_PREPARE : state < 7 ? NM_DEVICE_STATE_NEED_AUTH :
				ipv4 == 0 ? NM_DEVICE_STATE_IP_CONFIG : NM_DEVICE_STATE_ACTIVATED;
		if (state == 7)
			out[DEVICE_IPV4] = ipv4;
		return out;
	}

	/** switch the radio (NetworkManager's WirelessEnabled); the change comes back through stateChanged() */
	public static void setWirelessEnabled(boolean enabled) {
		nativeSetWirelessEnabled(enabled);
	}

	/** ask NetworkManager to scan; the answer comes through scanDone() */
	public static void requestScan() {
		if (isPresent())
			nativeRequestScan();
	}

	/** the access points NetworkManager has seen in its recent scans, as AOSP's scan results */
	public static List<ScanResult> getScanResults() {
		List<ScanResult> results = new ArrayList<>();
		Object[] records = isPresent() ? nativeGetAccessPoints() : null;
		if (records == null)
			return results;
		for (Object record : records) {
			ScanResult result = toScanResult((Object[])record);
			if (result != null)
				results.add(result);
		}
		return results;
	}

	/** the connection as ClientModeImpl's WifiInfo (before the redactions for the caller) */
	public static WifiInfo getConnectionInfo(int[] device) {
		WifiInfo info = new WifiInfo();
		if (device.length == RADIO_COUNT) {
			info.setSupplicantState(PHASES[device[RADIO_STATE]]);
			if (device[RADIO_FREQUENCY] != 0)
				info.setFrequency(device[RADIO_FREQUENCY]);
			info.setRssi(device[RADIO_RSSI]);
			info.setWifiStandard(device[RADIO_STANDARD]);
			if (device[RADIO_SECURITY] != WifiInfo.SECURITY_TYPE_UNKNOWN)
				info.setCurrentSecurityType(device[RADIO_SECURITY]);
			if (device[DEVICE_BITRATE] > 0) {
				info.setLinkSpeed(device[DEVICE_BITRATE] / 1000);
				info.setTxLinkSpeedMbps(device[DEVICE_BITRATE] / 1000);
			}
			setAddress(info, device[DEVICE_IPV4]);
			return info;
		}
		if (device[DEVICE_WIRELESS_ENABLED] == 0 || device[DEVICE_STATE] < NM_DEVICE_STATE_DISCONNECTED)
			return info;
		String mac = nativeGetMacAddress();
		if (mac != null)
			info.setMacAddress(mac.toLowerCase(java.util.Locale.ROOT));
		int state = device[DEVICE_STATE];
		info.setSupplicantState(supplicantState(state));
		Object[] ap = state >= NM_DEVICE_STATE_PREPARE && state <= NM_DEVICE_STATE_ACTIVATED ? nativeGetActiveAccessPoint() : null;
		if (ap == null)
			return info;
		int[] values = (int[])ap[2];
		info.setSSID(WifiSsid.fromBytes((byte[])ap[0]));
		info.setBSSID(((String)ap[1]).toLowerCase(java.util.Locale.ROOT));
		info.setRssi(rssiFromStrength(values[AP_STRENGTH]));
		info.setFrequency(values[AP_FREQUENCY]);
		/* NetworkManager's Bitrate is the transmit rate in kbit/s; it does not report the receive rate */
		int bitrate = device[DEVICE_BITRATE] / 1000;
		info.setLinkSpeed(bitrate);
		info.setTxLinkSpeedMbps(bitrate);
		info.setCurrentSecurityType(securityType(values));
		if (state >= NM_DEVICE_STATE_IP_CONFIG) {
			/* ATL has no WifiConfigManager: the one network it knows is the active connection */
			info.setNetworkId(0);
			int metered = device[DEVICE_METERED];
			info.setMeteredHint(metered == NM_METERED_YES || metered == NM_METERED_GUESS_YES);
			setAddress(info, device[DEVICE_IPV4]);
		}
		return info;
	}

	private static void setAddress(WifiInfo info, int ipv4) {
		if (ipv4 != 0) {
			try {
				info.setInetAddress(InetAddress.getByAddress(new byte[] {
				    (byte)(ipv4 >>> 24), (byte)(ipv4 >>> 16), (byte)(ipv4 >>> 8), (byte)ipv4 }));
			} catch (java.net.UnknownHostException ignored) {
			}
		}
	}

	/* NetworkManager's device state -> wpa_supplicant's state as ClientModeImpl reports it */
	private static android.net.wifi.SupplicantState supplicantState(int state) {
		if (state >= NM_DEVICE_STATE_IP_CONFIG && state <= NM_DEVICE_STATE_ACTIVATED)
			return android.net.wifi.SupplicantState.COMPLETED;
		if (state == NM_DEVICE_STATE_NEED_AUTH)
			return android.net.wifi.SupplicantState.FOUR_WAY_HANDSHAKE;
		if (state >= NM_DEVICE_STATE_PREPARE && state < NM_DEVICE_STATE_NEED_AUTH)
			return android.net.wifi.SupplicantState.ASSOCIATING;
		if (state == NM_DEVICE_STATE_DISCONNECTED)
			return android.net.wifi.SupplicantState.DISCONNECTED;
		return android.net.wifi.SupplicantState.INTERFACE_DISABLED;
	}

	/* the inverse of nm_wifi_utils_level_to_quality() (NetworkManager src/core/nm-core-utils.c): quality =
	 * 100 - (-40 - dBm) * 100 / 60 for -100..-40 dBm */
	static int rssiFromStrength(int strength) {
		return -40 - (100 - strength) * 60 / 100;
	}

	private static ScanResult toScanResult(Object[] record) {
		int[] values = (int[])record[2];
		int lastSeen = values[AP_LAST_SEEN];
		if (lastSeen < 0) // never in a scan result
			return null;
		ScanResult result = new ScanResult();
		result.setWifiSsid(WifiSsid.fromBytes((byte[])record[0]));
		result.BSSID = ((String)record[1]).toLowerCase(java.util.Locale.ROOT);
		result.capabilities = capabilities(values);
		result.level = rssiFromStrength(values[AP_STRENGTH]);
		result.frequency = values[AP_FREQUENCY];
		/* LastSeen is in CLOCK_BOOTTIME seconds, ScanResult.timestamp in microseconds since boot */
		result.timestamp = lastSeen * 1000000L;
		result.channelWidth = channelWidth(values[AP_BANDWIDTH]);
		/* ScanDetail always sets the elements parsed from the frame (getInformationElements() needs the array);
		 * NetworkManager does not pass them on */
		result.informationElements = new ScanResult.InformationElement[0];
		return result;
	}

	/* ScanResult.CHANNEL_WIDTH_* for NetworkManager's Bandwidth in MHz (0: not reported) */
	private static int channelWidth(int mhz) {
		switch (mhz) {
			case 40:
				return ScanResult.CHANNEL_WIDTH_40MHZ;
			case 80:
				return ScanResult.CHANNEL_WIDTH_80MHZ;
			case 160:
				return ScanResult.CHANNEL_WIDTH_160MHZ;
			case 320:
				return ScanResult.CHANNEL_WIDTH_320MHZ;
			default:
				return ScanResult.CHANNEL_WIDTH_20MHZ;
		}
	}

	/* AOSP InformationElementUtil.Capabilities.generateCapabilitiesString() from NetworkManager's flags. The order
	 * of the elements is lost: RSN before WPA (the order in a beacon), key managements and ciphers by suite number
	 * (802.1X 1, PSK 2, SAE 8, Suite B 12, OWE 18; TKIP 2, CCMP 4) */
	static String capabilities(int[] values) {
		StringBuilder capabilities = new StringBuilder();
		int rsn = values[AP_RSN_FLAGS];
		int wpa = values[AP_WPA_FLAGS];
		List<String> protocols = new ArrayList<>();
		List<List<String>> akms = new ArrayList<>();
		List<List<String>> ciphers = new ArrayList<>();
		int rsnAkm = rsn & (NM_802_11_AP_SEC_KEY_MGMT_802_1X | NM_802_11_AP_SEC_KEY_MGMT_PSK | NM_802_11_AP_SEC_KEY_MGMT_SAE
		                    | NM_802_11_AP_SEC_KEY_MGMT_EAP_SUITE_B_192 | NM_802_11_AP_SEC_KEY_MGMT_OWE);
		if (rsnAkm != 0 || (rsn & (NM_802_11_AP_SEC_PAIR_TKIP | NM_802_11_AP_SEC_PAIR_CCMP)) != 0) {
			protocols.add("RSN");
			akms.add(keyManagements(rsn));
			ciphers.add(pairwiseCiphers(rsn));
		}
		if ((rsn & NM_802_11_AP_SEC_KEY_MGMT_OWE_TM) != 0) { // the OWE transition element
			protocols.add("RSN");
			akms.add(java.util.Collections.singletonList("OWE_TRANSITION"));
			ciphers.add(java.util.Collections.singletonList("CCMP-128"));
		}
		if (wpa != 0) {
			protocols.add("WPA");
			akms.add(keyManagements(wpa));
			ciphers.add(pairwiseCiphers(wpa));
		}
		if (protocols.isEmpty() && (values[AP_FLAGS] & NM_802_11_AP_FLAGS_PRIVACY) != 0)
			capabilities.append("[WEP]");
		for (int i = 0; i < protocols.size(); i++) {
			String capability = perProtocol(protocols.get(i), akms.get(i), ciphers.get(i));
			if (!capability.contains("EAP_SUITE_B_192") && (capability.contains("RSN-EAP") || capability.contains("RSN-FT/EAP")
			                                                || capability.contains("RSN-PSK") || capability.contains("RSN-FT/PSK"))) {
				StringBuilder wpa2 = new StringBuilder("[WPA2");
				for (int j = 0; j < akms.get(i).size(); j++) {
					wpa2.append(j == 0 ? "-" : "+").append(akms.get(i).get(j));
					if (capability.contains("SAE")) // WPA3/WPA2 transition mode
						break;
				}
				for (int j = 0; j < ciphers.get(i).size(); j++)
					wpa2.append(j == 0 ? "-" : "+").append(ciphers.get(i).get(j));
				capabilities.append(wpa2).append("]");
			}
			capabilities.append(capability);
		}
		int mode = values[AP_MODE];
		if (mode == NM_802_11_MODE_INFRA)
			capabilities.append("[ESS]");
		if (mode == NM_802_11_MODE_ADHOC)
			capabilities.append("[IBSS]");
		if ((values[AP_FLAGS] & NM_802_11_AP_FLAGS_WPS) != 0)
			capabilities.append("[WPS]");
		return capabilities.toString();
	}

	private static String perProtocol(String protocol, List<String> akms, List<String> ciphers) {
		StringBuilder capability = new StringBuilder("[").append(protocol);
		for (int j = 0; j < akms.size(); j++)
			capability.append(j == 0 ? "-" : "+").append(akms.get(j));
		for (int j = 0; j < ciphers.size(); j++)
			capability.append(j == 0 ? "-" : "+").append(ciphers.get(j));
		return capability.append("]").toString();
	}

	/* InformationElementUtil.Capabilities.keyManagementToString() */
	private static List<String> keyManagements(int flags) {
		List<String> list = new ArrayList<>();
		if ((flags & NM_802_11_AP_SEC_KEY_MGMT_802_1X) != 0)
			list.add("EAP/SHA1");
		if ((flags & NM_802_11_AP_SEC_KEY_MGMT_PSK) != 0)
			list.add("PSK");
		if ((flags & NM_802_11_AP_SEC_KEY_MGMT_SAE) != 0)
			list.add("SAE");
		if ((flags & NM_802_11_AP_SEC_KEY_MGMT_EAP_SUITE_B_192) != 0)
			list.add("EAP_SUITE_B_192");
		if ((flags & NM_802_11_AP_SEC_KEY_MGMT_OWE) != 0)
			list.add("OWE");
		return list;
	}

	/* InformationElementUtil.Capabilities.cipherToString() */
	private static List<String> pairwiseCiphers(int flags) {
		List<String> list = new ArrayList<>();
		if ((flags & NM_802_11_AP_SEC_PAIR_TKIP) != 0)
			list.add("TKIP");
		if ((flags & NM_802_11_AP_SEC_PAIR_CCMP) != 0)
			list.add("CCMP-128");
		return list;
	}

	/* WifiInfo.SECURITY_TYPE_* of the connected access point (ClientModeImpl takes it from the network it
	 * connected with; NetworkManager gives the access point's flags) */
	private static int securityType(int[] values) {
		int sec = values[AP_RSN_FLAGS] | values[AP_WPA_FLAGS];
		if ((sec & NM_802_11_AP_SEC_KEY_MGMT_EAP_SUITE_B_192) != 0)
			return WifiInfo.SECURITY_TYPE_EAP_WPA3_ENTERPRISE_192_BIT;
		if ((sec & NM_802_11_AP_SEC_KEY_MGMT_SAE) != 0)
			return WifiInfo.SECURITY_TYPE_SAE;
		if ((sec & NM_802_11_AP_SEC_KEY_MGMT_802_1X) != 0)
			return WifiInfo.SECURITY_TYPE_EAP;
		if ((sec & NM_802_11_AP_SEC_KEY_MGMT_PSK) != 0)
			return WifiInfo.SECURITY_TYPE_PSK;
		if ((sec & (NM_802_11_AP_SEC_KEY_MGMT_OWE | NM_802_11_AP_SEC_KEY_MGMT_OWE_TM)) != 0)
			return WifiInfo.SECURITY_TYPE_OWE;
		if ((values[AP_FLAGS] & NM_802_11_AP_FLAGS_PRIVACY) != 0)
			return WifiInfo.SECURITY_TYPE_WEP;
		return WifiInfo.SECURITY_TYPE_OPEN;
	}

	private static native boolean nativeInit();
	private static native int[] nativeGetDevice();
	private static native String nativeGetMacAddress();
	/* records {byte[] ssid, String bssid, int[] AP_* values} */
	private static native Object[] nativeGetAccessPoints();
	private static native Object[] nativeGetActiveAccessPoint();
	private static native void nativeRequestScan();
	private static native void nativeSetWirelessEnabled(boolean enabled);

	/* NetworkManager finished a scan (LastScan changed: success) or refused the request (failure) */
	@Export
	static void scanDone(boolean success) {
		WifiServiceImpl.get().onScanDone(success);
	}

	/* the radio, the device state or the connection changed */
	@Export
	static void stateChanged() {
		WifiServiceImpl.get().onStateChanged();
	}
}
