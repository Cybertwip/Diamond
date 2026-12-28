package android.net.wifi;

import android.os.Bundle;
import java.util.Arrays;
import java.util.List;
import junit.framework.TestCase;

public class WifiStateTest extends TestCase {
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
