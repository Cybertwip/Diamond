package com.android.server.wifi;

import android.content.ContextWrapper;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.net.wifi.ScanResult;
import android.net.wifi.SupplicantState;
import android.net.wifi.WifiAvailableChannel;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiManager;
import android.net.wifi.WifiScanner;
import android.os.Looper;
import java.io.BufferedReader;
import java.io.StringReader;
import java.util.ArrayList;
import junit.framework.TestCase;

@SuppressWarnings("deprecation")
public class NetworkManagerWifiTest extends TestCase {
    private static final int ADDRESS = 0xc0000201;

    private static final class Caller extends ContextWrapper {
        boolean access = true, nearby = true;
        final PackageManager permissions = new PackageManager() {
            @Override public int checkPermission(String permission, String pkg) {
                if (android.Manifest.permission.ACCESS_WIFI_STATE.equals(permission) && access)
                    return PERMISSION_GRANTED;
                if ("android.permission.NEARBY_WIFI_DEVICES".equals(permission) && nearby)
                    return PERMISSION_GRANTED;
                return PERMISSION_DENIED;
            }
        };
        Caller() { super(null); }
        @Override public String getPackageName() { return "test.radio"; }
        @Override public PackageManager getPackageManager() { return permissions; }
        @Override public ApplicationInfo getApplicationInfo() {
            ApplicationInfo info = new ApplicationInfo();
            info.targetSdkVersion = 36;
            return info;
        }
    }

    private static Caller caller() {
        String library = System.getProperty("atl.activity.native");
        if (library != null) System.load(library);
        if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
        return new Caller();
    }

    public void testStateChangesUseOriginalExecutorAndCancelQueuedDelivery() {
        Caller context = caller();
        WifiServiceImpl service = new WifiServiceImpl(false);
        int[] off = NetworkManagerWifi.parseRadio(null, false, 0);
        int[] scanning = NetworkManagerWifi.parseRadio("1 2 0 -127 0 0 -1", true, 0);
        int[] up = NetworkManagerWifi.parseRadio("1 7 2412 -51 72 4 2", true, ADDRESS);
        service.updateState(off, null);
        int[] calls = {0};
        ArrayList<Runnable> pending = new ArrayList<>();
        WifiManager.WifiStateChangedListener listener = () -> calls[0]++;
        service.addWifiStateChangedListener(context, pending::add, listener);
        service.addWifiStateChangedListener(context, ignored -> fail("second registration"), listener);
        service.updateState(scanning, null);
        service.updateState(up, null);
        assertEquals(1, pending.size());
        assertEquals(0, calls[0]);
        pending.remove(0).run();
        assertEquals(1, calls[0]);
        service.updateState(off, null);
        service.removeWifiStateChangedListener(context, listener);
        service.addWifiStateChangedListener(context, Runnable::run, listener);
        pending.remove(0).run();
        assertEquals(1, calls[0]);
        service.updateState(up, null);
        assertEquals(2, calls[0]);
        service.removeWifiStateChangedListener(context, listener);
        service.updateState(off, null);
        assertEquals(2, calls[0]);
    }

    private static void denied(Runnable query) {
        try { query.run(); fail("missing Wi-Fi permission"); }
        catch (SecurityException expected) {}
    }

    public void testScanRegistrationChangesExecutorAndCancelsQueuedCall() {
        Caller context = caller();
        WifiServiceImpl service = new WifiServiceImpl(false);
        int[] calls = {0};
        ArrayList<Runnable> pending = new ArrayList<>();
        WifiManager.ScanResultsCallback callback = new WifiManager.ScanResultsCallback() {
            @Override public void onScanResultsAvailable() { calls[0]++; }
        };
        service.registerScanResultsCallback(context, ignored -> fail("old executor"), callback);
        service.registerScanResultsCallback(context, pending::add, callback);
        service.sendScanResultsAvailableToCallbacks();
        assertEquals(1, pending.size());
        context.access = false;
        denied(() -> service.unregisterScanResultsCallback(context, callback));
        context.access = true;
        pending.remove(0).run();
        assertEquals(1, calls[0]);
        service.sendScanResultsAvailableToCallbacks();
        service.unregisterScanResultsCallback(context, callback);
        pending.remove(0).run();
        assertEquals(1, calls[0]);
    }

    public void testStatePermissionsAndRegulatoryQueries() {
        Caller context = caller();
        WifiManager wifi = new WifiManager(context);
        context.access = false;
        denied(wifi::getDhcpInfo);
        denied(wifi::isAutoWakeupEnabled);
        denied(wifi::isWifiPasspointEnabled);
        denied(() -> wifi.isCarrierNetworkOffloadEnabled(1, false));
        denied(wifi::getStaConcurrencyForMultiInternetMode);
        denied(() -> wifi.addWifiStateChangedListener(Runnable::run, () -> {}));
        context.access = true;
        assertFalse(wifi.isAutoWakeupEnabled());
        assertFalse(wifi.isWifiPasspointEnabled());
        assertFalse(wifi.isCarrierNetworkOffloadEnabled(1, true));
        assertEquals(WifiManager.WIFI_MULTI_INTERNET_MODE_DISABLED, wifi.getStaConcurrencyForMultiInternetMode());
        int sta = WifiAvailableChannel.OP_MODE_STA;
        context.nearby = false;
        denied(() -> wifi.getAllowedChannels(WifiScanner.WIFI_BAND_24_GHZ, sta));
        context.nearby = true;
        try { wifi.getAllowedChannels(WifiScanner.WIFI_BAND_5_GHZ, sta); fail(); }
        catch (IllegalArgumentException expected) {}
        try { wifi.getUsableChannels(WifiScanner.WIFI_BAND_5_GHZ_WITH_DFS, sta); fail(); }
        catch (UnsupportedOperationException expected) {}
    }

    public void testDhcpFieldsUseOnlyTheWlanDefault() throws Exception {
        assertEquals(0, NetworkManagerWifi.prefixToDhcpMask(0));
        assertEquals(0x00ffffff, NetworkManagerWifi.prefixToDhcpMask(24));
        assertEquals(0x80ffffff, NetworkManagerWifi.prefixToDhcpMask(25));
        assertEquals(-1, NetworkManagerWifi.prefixToDhcpMask(32));
        String routes = "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
                + "eth0 00000000 0100000A 0003 0 0 1 00000000\n"
                + "wlan0 0002A8C0 0302A8C0 0003 0 0 1 00FFFFFF\n"
                + "wlan0 00000000 0202A8C0 0203 0 0 1 00000000\n"
                + "wlan0 00000000 0302A8C0 0003 0 0 30 00000000\n"
                + "wlan0\t00000000\t0102A8C0\t0003\t0\t0\t10\t00000000\n"
                + "wlan0 00000000 invalid! 0003 0 0 0 00000000\n";
        assertEquals(0x0102a8c0, NetworkManagerWifi.wlanGateway(new BufferedReader(new StringReader(routes))));
    }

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
