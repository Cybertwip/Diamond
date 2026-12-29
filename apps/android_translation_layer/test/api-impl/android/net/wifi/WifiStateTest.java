package android.net.wifi;

import android.content.ContextWrapper;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.net.MacAddress;
import android.net.wifi.p2p.WifiP2pConfig;
import android.net.wifi.p2p.WifiP2pDevice;
import android.net.wifi.p2p.WifiP2pManager;
import android.net.wifi.util.BuildProperties;
import android.os.Build;
import android.os.Bundle;
import android.os.Looper;
import java.util.Arrays;
import java.util.List;
import junit.framework.TestCase;

public class WifiStateTest extends TestCase {
    private static class Caller extends ContextWrapper {
        boolean nearby = true, rtt;
        Caller() { super(null); }
        @Override public String getPackageName() { return "test.wifi"; }
        @Override public ApplicationInfo getApplicationInfo() {
            ApplicationInfo app = new ApplicationInfo();
            app.targetSdkVersion = 36;
            return app;
        }
        @Override public PackageManager getPackageManager() {
            return new PackageManager() {
                @Override public boolean hasSystemFeature(String name) {
                    return rtt && "android.hardware.wifi.rtt".equals(name);
                }
                @Override public int checkPermission(String permission, String pkg) {
                    if (android.Manifest.permission.ACCESS_WIFI_STATE.equals(permission)
                            || (nearby && "android.permission.NEARBY_WIFI_DEVICES".equals(permission)))
                        return PERMISSION_GRANTED;
                    return PERMISSION_DENIED;
                }
            };
        }
    }

    private static Caller caller() {
        String library = System.getProperty("atl.activity.native");
        if (library != null) System.load(library);
        if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
        return new Caller();
    }

    public void testBuildPropertiesReflectRuntime() {
        caller();
        BuildProperties props = BuildProperties.getInstance();
        assertSame(props, BuildProperties.getInstance());
        assertEquals(Build.TYPE.equals("eng"), props.isEngBuild());
        assertEquals(Build.TYPE.equals("userdebug"), props.isUserdebugBuild());
        assertEquals(Build.TYPE.equals("user"), props.isUserBuild());
    }

    public void testPreferredChannelLimit() {
        WifiManager wifi = new WifiManager(caller());
        int[] channels = {2412, 2417, 2422, 2427, 2432};
        assertEquals(channels.length, wifi.getMaxNumberOfChannelsPerNetworkSpecifierRequest());
        WifiNetworkSpecifier.Builder builder = new WifiNetworkSpecifier.Builder().setSsid("test");
        assertSame(builder, builder.setPreferredChannelsFrequenciesMhz(channels));
        try {
            builder.setPreferredChannelsFrequenciesMhz(new int[]{2412, 2417, 2422, 2427, 2432, 2437});
            fail();
        } catch (IllegalArgumentException expected) {}
        assertTrue(Arrays.equals(channels, builder.build().getPreferredChannelFrequenciesMhz()));
    }

    public void testP2pChannelClosureAndOptionalCallback() throws Exception {
        caller();
        WifiP2pManager manager = new WifiP2pManager();
        // No physical P2P backend is available to hand out a channel.
        java.lang.reflect.Constructor<WifiP2pManager.Channel> ctor =
            WifiP2pManager.Channel.class.getDeclaredConstructor();
        ctor.setAccessible(true);
        WifiP2pManager.Channel channel = ctor.newInstance();
        manager.discoverPeers(channel, null);
        channel.close();
        channel.close();
        try { manager.discoverPeers(channel, null); fail(); }
        catch (IllegalStateException expected) {}
        WifiP2pManager.ExternalApproverRequestListener legacy = new WifiP2pManager.ExternalApproverRequestListener() {
            public void onAttached(MacAddress address) { fail(); }
            public void onDetached(MacAddress address, int reason) { fail(); }
            public void onConnectionRequested(int type, WifiP2pConfig config, WifiP2pDevice device) { fail(); }
            public void onPinGenerated(MacAddress address, String pin) { fail(); }
        };
        legacy.onPasswordGenerated(MacAddress.fromString("02:00:00:00:00:01"), "example");
    }

    public void testRadioFeaturesRequireBackendSupport() {
        Caller caller = caller();
        WifiManager wifi = new WifiManager(caller);
        assertFalse(wifi.isDeviceToApRttSupported());
        caller.rtt = true;
        assertTrue(wifi.isDeviceToApRttSupported());
        assertFalse(wifi.isAggressiveRoamingModeSupported());
        assertFalse(wifi.isBridgedApConcurrencySupported());
        assertFalse(wifi.isD2dSupportedWhenInfraStaDisabled());
        assertFalse(wifi.isDecoratedIdentitySupported());
        assertFalse(wifi.isDualBandSimultaneousSupported());
        assertFalse(wifi.isEasyConnectEnrolleeResponderModeSupported());
        assertFalse(wifi.isEasyConnectSupported());
        assertFalse(wifi.isEnhancedPowerReportingSupported());
        assertFalse(wifi.isMakeBeforeBreakWifiSwitchingSupported());
        assertFalse(wifi.isPasspointTermsAndConditionsSupported());
        assertFalse(wifi.isPreferredNetworkOffloadSupported());
        assertFalse(wifi.isStaApConcurrencySupported());
        assertFalse(wifi.isStaBridgedApConcurrencySupported());
        assertFalse(wifi.isStaConcurrencyForLocalOnlyConnectionsSupported());
        assertFalse(wifi.isStaConcurrencyForMultiInternetSupported());
        assertFalse(wifi.isTdlsSupported());
        assertFalse(wifi.isTidToLinkMappingNegotiationSupported());
        assertFalse(wifi.isTlsMinimumVersionSupported());
        assertFalse(wifi.isTlsV13Supported());
        assertFalse(wifi.isTrustOnFirstUseSupported());
        assertFalse(wifi.isWifiDisplayR2Supported());
        assertFalse(wifi.isWpa3SaeH2eSupported());
        assertFalse(wifi.isScanAlwaysAvailable());
    }

    public void testChannelQueriesRequirePermissionAndValidBand() {
        Caller caller = caller();
        WifiManager wifi = new WifiManager(caller);
        int mode = WifiAvailableChannel.OP_MODE_STA;
        int band = WifiScanner.WIFI_BAND_5_GHZ_WITH_DFS;
        caller.nearby = false;
        try { wifi.getAllowedChannels(band, mode); fail(); } catch (SecurityException expected) {}
        try { wifi.getUsableChannels(band, mode); fail(); } catch (SecurityException expected) {}
        caller.nearby = true;
        try { wifi.getAllowedChannels(WifiScanner.WIFI_BAND_5_GHZ, mode); fail(); }
        catch (IllegalArgumentException expected) {}
        try { wifi.getUsableChannels(WifiScanner.WIFI_BAND_BOTH, mode); fail(); }
        catch (IllegalArgumentException expected) {}
        try { wifi.getAllowedChannels(band, mode); fail(); } catch (UnsupportedOperationException expected) {}
        try { wifi.getUsableChannels(band, mode); fail(); } catch (UnsupportedOperationException expected) {}
    }

    public void testP2pPrerequisitesAndRegistration() {
        WifiP2pManager p2p = new WifiP2pManager();
        Caller caller = caller();
        try { p2p.initialize(null, null, null); fail(); } catch (NullPointerException expected) {}
        assertNull(p2p.initialize(caller, Looper.getMainLooper(), null));
        assertFalse(p2p.isSetVendorElementsSupported());
        assertFalse(p2p.isChannelConstrainedDiscoverySupported());
        assertFalse(p2p.isGroupClientRemovalSupported());
        assertFalse(p2p.isGroupOwnerIPv6LinkLocalAddressProvided());
        assertFalse(p2p.isWiFiDirectR2Supported());
        assertFalse(p2p.isPccModeSupported());
        try { p2p.discoverPeers(null, null); fail(); } catch (IllegalArgumentException expected) {}
        try { p2p.discoverPeersOnSocialChannels(null, null); fail(); }
        catch (UnsupportedOperationException expected) {}
        try { p2p.removeClient(null, null, null); fail(); } catch (UnsupportedOperationException expected) {}
        try { p2p.setVendorElements(null, null, null); fail(); } catch (UnsupportedOperationException expected) {}
        WifiP2pManager.WifiP2pListener listener = new WifiP2pManager.WifiP2pListener() {};
        try { p2p.registerWifiP2pListener(null, listener); fail(); } catch (NullPointerException expected) {}
        try { p2p.registerWifiP2pListener(Runnable::run, null); fail(); } catch (NullPointerException expected) {}
        caller.nearby = false;
        try { p2p.registerWifiP2pListener(Runnable::run, listener); fail(); } catch (SecurityException expected) {}
        caller.nearby = true;
        p2p.registerWifiP2pListener(command -> fail(), listener);
        p2p.unregisterWifiP2pListener(listener);
        p2p.unregisterWifiP2pListener(listener);
    }

    private void check(String capabilities, int... expected) {
        ScanResult result = new ScanResult();
        result.capabilities = capabilities;
        assertTrue(capabilities, Arrays.equals(expected, result.getSecurityTypes()));
    }

    public void testPersonalAkmOrderAndUnknownEncryption() {
        check("[ESS]", WifiInfo.SECURITY_TYPE_OPEN);
        check("[OWE_TRANSITION][ESS]", WifiInfo.SECURITY_TYPE_OPEN, WifiInfo.SECURITY_TYPE_OWE);
        check("[RSN-OWE-CCMP]", WifiInfo.SECURITY_TYPE_OWE);
        check("[WAPI-PSK-SMS4]", WifiInfo.SECURITY_TYPE_WAPI_PSK);
        check("[WAPI-CERT-SMS4]", WifiInfo.SECURITY_TYPE_WAPI_CERT);
        check("[WEP]", WifiInfo.SECURITY_TYPE_WEP);
        check("[RSN-PSK+SAE-CCMP][ESS]", WifiInfo.SECURITY_TYPE_PSK, WifiInfo.SECURITY_TYPE_SAE);
        check("[RSN-FT/SAE-CCMP]", WifiInfo.SECURITY_TYPE_SAE);
        check("[RSN-DPP-CCMP]", WifiInfo.SECURITY_TYPE_DPP);
        check("[RSN-?-CCMP]");
    }

    public void testEnterpriseAndPasspoint() {
        check("[RSN-EAP/SHA1+EAP/SHA256-CCMP][MFPC]", WifiInfo.SECURITY_TYPE_EAP,
                WifiInfo.SECURITY_TYPE_EAP_WPA3_ENTERPRISE);
        check("[RSN-EAP_SUITE_B_192-GCMP][MFPR]", WifiInfo.SECURITY_TYPE_EAP_WPA3_ENTERPRISE_192_BIT);
        check("[RSN-EAP/SHA1+EAP/SHA256-TKIP][MFPC]", WifiInfo.SECURITY_TYPE_EAP);
        ScanResult result = new ScanResult();
        result.capabilities = "[RSN-EAP/SHA256-CCMP][MFPR][MFPC]";
        result.setFlag(ScanResult.FLAG_PASSPOINT_NETWORK);
        assertTrue(Arrays.equals(new int[] {WifiInfo.SECURITY_TYPE_EAP_WPA3_ENTERPRISE,
                WifiInfo.SECURITY_TYPE_PASSPOINT_R1_R2, WifiInfo.SECURITY_TYPE_PASSPOINT_R3},
                result.getSecurityTypes()));
    }

    public void testChannelDataAggregatesWithoutIdentifiers() {
        ScanResult one = new ScanResult(), two = new ScanResult(), three = new ScanResult();
        one.frequency = two.frequency = 2412;
        three.frequency = 5180;
        List<Bundle> channels = WifiManager.channelData(Arrays.asList(three, one, two, new ScanResult()));
        assertEquals(2, channels.size());
        assertEquals(2, channels.get(0).size());
        assertEquals(2412, channels.get(0).getInt(WifiManager.CHANNEL_DATA_KEY_FREQUENCY_MHZ));
        assertEquals(2, channels.get(0).getInt(WifiManager.CHANNEL_DATA_KEY_NUM_AP));
        assertEquals(1, channels.get(1).getInt(WifiManager.CHANNEL_DATA_KEY_NUM_AP));
    }
}
