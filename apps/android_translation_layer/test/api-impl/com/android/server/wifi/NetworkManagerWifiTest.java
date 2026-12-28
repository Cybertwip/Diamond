package com.android.server.wifi;

import android.net.wifi.ScanResult;
import android.net.wifi.SupplicantState;
import android.net.wifi.WifiInfo;
import junit.framework.TestCase;

@SuppressWarnings("deprecation")
public class NetworkManagerWifiTest extends TestCase {
    private static final int ADDRESS = 0xc0000201;

    public void testAssociatedLinkWithoutIdentifiers() {
        int[] device = NetworkManagerWifi.parseRadio("1 7 2437 -67 54 4 2", true, ADDRESS);
        assertEquals(1, device[NetworkManagerWifi.DEVICE_WIRELESS_ENABLED]);
        assertEquals(NetworkManagerWifi.NM_WIFI_DEVICE_CAP_FREQ_VALID | NetworkManagerWifi.NM_WIFI_DEVICE_CAP_FREQ_2GHZ,
                device[NetworkManagerWifi.DEVICE_CAPABILITIES]);
        WifiInfo wifi = NetworkManagerWifi.getConnectionInfo(device);
        wifi = wifi.makeCopy(wifi.getApplicableRedactions());
        assertEquals(SupplicantState.COMPLETED, wifi.getSupplicantState());
        assertEquals(2437, wifi.getFrequency());
        assertEquals(ScanResult.WIFI_STANDARD_11N, wifi.getWifiStandard());
        assertEquals(-67, wifi.getRssi());
        assertEquals(54, wifi.getTxLinkSpeedMbps());
        assertEquals(WifiInfo.SECURITY_TYPE_PSK, wifi.getCurrentSecurityType());
        assertEquals(0x010200c0, wifi.getIpAddress());
        assertEquals("02:00:00:00:00:00", wifi.getBSSID());
        assertEquals(-1, wifi.getNetworkId());
    }

    public void testDisabledOrScanningNeverReusesAddress() {
        int[] off = NetworkManagerWifi.parseRadio("1 0 0 -127 0 0 -1", true, ADDRESS);
        assertEquals(0, off[NetworkManagerWifi.DEVICE_WIRELESS_ENABLED]);
        assertEquals(SupplicantState.INTERFACE_DISABLED, NetworkManagerWifi.getConnectionInfo(off).getSupplicantState());
        int[] disconnected = NetworkManagerWifi.parseRadio("1 2 2437 -56 34 5 2", true, ADDRESS);
        assertEquals(1, disconnected[NetworkManagerWifi.DEVICE_WIRELESS_ENABLED]);
        WifiInfo wifi = NetworkManagerWifi.getConnectionInfo(disconnected);
        assertEquals(SupplicantState.SCANNING, wifi.getSupplicantState());
        assertEquals(0, wifi.getIpAddress());
        assertEquals(WifiInfo.SECURITY_TYPE_UNKNOWN, wifi.getCurrentSecurityType());
        assertEquals(WifiInfo.INVALID_RSSI, wifi.getRssi());
        assertEquals(ScanResult.WIFI_STANDARD_UNKNOWN, wifi.getWifiStandard());
    }

    public void testLegacyDashboardAndMalformedDataUseWlanInterfaceOnly() {
        int[] off = NetworkManagerWifi.parseRadio(null, false, 0);
        assertEquals(0, off[NetworkManagerWifi.DEVICE_WIRELESS_ENABLED]);
        int[] up = NetworkManagerWifi.parseRadio("1 7 2412 ??? 5 4 2", true, 0);
        assertEquals(NetworkManagerWifi.NM_DEVICE_STATE_DISCONNECTED, up[NetworkManagerWifi.DEVICE_STATE]);
        int[] legacy = NetworkManagerWifi.parseRadio(null, true, ADDRESS);
        WifiInfo wifi = NetworkManagerWifi.getConnectionInfo(legacy);
        assertEquals(SupplicantState.COMPLETED, wifi.getSupplicantState());
        assertEquals(0x010200c0, wifi.getIpAddress());
        assertEquals(WifiInfo.INVALID_RSSI, wifi.getRssi());
    }

    public void testNetworkManagerFlagsProduceAnActualTransitionNetwork() {
        int[] flags = {54, 2437, 1, 0, 0x100 | 0x400 | 0x8, 2, 123, 20};
        ScanResult result = new ScanResult();
        result.capabilities = NetworkManagerWifi.capabilities(flags);
        int[] types = result.getSecurityTypes();
        assertEquals(2, types.length);
        assertEquals(WifiInfo.SECURITY_TYPE_PSK, types[0]);
        assertEquals(WifiInfo.SECURITY_TYPE_SAE, types[1]);
    }
}
