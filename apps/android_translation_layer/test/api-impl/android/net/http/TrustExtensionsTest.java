// SPDX-License-Identifier: GPL-3.0-only
package android.net.http;

import android.net.SSLCertificateSocketFactory;
import android.net.ssl.EchConfigList;
import android.net.ssl.SSLSockets;
import java.lang.reflect.Field;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Collections;
import java.util.List;
import javax.net.ssl.HandshakeCompletedListener;
import javax.net.ssl.SSLSession;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;
import junit.framework.TestCase;

public class TrustExtensionsTest extends TestCase {
    @SuppressWarnings("deprecation")
    public void testInsecureManagerIsOptIn() throws Exception {
        Field secure = SSLCertificateSocketFactory.class.getDeclaredField("mSecure");
        secure.setAccessible(true);
        assertTrue(secure.getBoolean(SSLCertificateSocketFactory.getDefault(1)));
        assertTrue(secure.getBoolean(SSLCertificateSocketFactory.getDefault(1, null)));
        assertFalse(secure.getBoolean(SSLCertificateSocketFactory.getInsecure(1, null)));
        Field managers = SSLCertificateSocketFactory.class.getDeclaredField("INSECURE_TRUST_MANAGER");
        managers.setAccessible(true);
        X509TrustManager insecure = (X509TrustManager) ((TrustManager[]) managers.get(null))[0];
        assertNull(insecure.getAcceptedIssuers());
        insecure.checkClientTrusted(new X509Certificate[0], "RSA");
        insecure.checkServerTrusted(new X509Certificate[0], "RSA");
    }

    private static class TestSocket extends com.android.org.conscrypt.OpenSSLSocketImpl {
        TestSocket() { super(null); }
        public void setUseSessionTickets(boolean enabled) { fail(); }
        public void setHostname(String host) { fail(); }
        public byte[] getAlpnSelectedProtocol() { throw new AssertionError(); }
        public void setAlpnProtocols(byte[] protocols) { fail(); }
        public String[] getSupportedCipherSuites() { throw new AssertionError(); }
        public String[] getEnabledCipherSuites() { throw new AssertionError(); }
        public void setEnabledCipherSuites(String[] suites) { fail(); }
        public String[] getSupportedProtocols() { throw new AssertionError(); }
        public String[] getEnabledProtocols() { throw new AssertionError(); }
        public void setEnabledProtocols(String[] protocols) { fail(); }
        public SSLSession getSession() { throw new AssertionError(); }
        public void addHandshakeCompletedListener(HandshakeCompletedListener l) { fail(); }
        public void removeHandshakeCompletedListener(HandshakeCompletedListener l) { fail(); }
        public void startHandshake() { fail(); }
        public void setUseClientMode(boolean client) { fail(); }
        public boolean getUseClientMode() { throw new AssertionError(); }
        public void setNeedClientAuth(boolean need) { fail(); }
        public boolean getNeedClientAuth() { throw new AssertionError(); }
        public void setWantClientAuth(boolean want) { fail(); }
        public boolean getWantClientAuth() { throw new AssertionError(); }
        public void setEnableSessionCreation(boolean enable) { fail(); }
        public boolean getEnableSessionCreation() { throw new AssertionError(); }
    }

    public void testEchUnavailableBeforeHandshake() throws Exception {
        byte[] raw = {0, 1, 5};
        EchConfigList list = EchConfigList.fromBytes(raw);
        raw[2] = 0;
        assertEquals(5, list.toBytes()[2]);
        try (TestSocket socket = new TestSocket()) {
            assertTrue(SSLSockets.isSupportedSocket(socket));
            try { SSLSockets.setEchConfigList(socket, null); fail(); }
            catch (NullPointerException expected) {}
            try { SSLSockets.setEchConfigList(socket, list); fail(); }
            catch (UnsupportedOperationException expected) {}
        }
    }

    public static class BasicManager implements X509TrustManager {
        public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
        public void checkClientTrusted(X509Certificate[] chain, String method) { fail(); }
        public void checkServerTrusted(X509Certificate[] chain, String method) { fail(); }
    }

    public static class Manager extends BasicManager {
        String checked;
        final CertificateException rejected = new CertificateException("rejected by provider");
        public List<X509Certificate> checkServerTrusted(X509Certificate[] chain, String type, String host)
                throws CertificateException {
            checked = type + " " + host;
            if (!"valid.test".equals(host)) throw rejected;
            return Collections.emptyList();
        }
    }

    public static class WithStatus extends Manager {
        public List<X509Certificate> checkServerTrusted(X509Certificate[] chain, byte[] ocsp, byte[] sct,
                String type, String host) throws CertificateException {
            assertEquals(2, ocsp.length);
            assertEquals(5, sct.length);
            return checkServerTrusted(chain, type, host);
        }
        public boolean isSameTrustConfiguration(String a, String b) { return a.equals(b); }
    }

    public void testValidationIsNeverSkipped() throws Exception {
        Manager provider = new Manager();
        X509TrustManagerExtensions ext = new X509TrustManagerExtensions(provider);
        X509Certificate[] chain = new X509Certificate[1];
        try {
            ext.checkServerTrusted(chain, "RSA", "reject.test");
            fail();
        } catch (CertificateException e) {
            assertSame(provider.rejected, e);
        }
        assertEquals("RSA reject.test", provider.checked);
        assertTrue(ext.checkServerTrusted(chain, "RSA", "valid.test").isEmpty());
        assertEquals("RSA valid.test", provider.checked);
        assertTrue(ext.isSameTrustConfiguration("a.test", "b.test"));
        try {
            ext.checkServerTrusted(chain, null, null, "RSA", "valid.test");
            fail();
        } catch (IllegalArgumentException expected) {}
        try {
            new X509TrustManagerExtensions(new BasicManager());
            fail();
        } catch (IllegalArgumentException expected) {}
    }

    public void testProviderStatusAndHostPolicy() throws Exception {
        WithStatus provider = new WithStatus();
        X509TrustManagerExtensions ext = new X509TrustManagerExtensions(provider);
        assertFalse(ext.isSameTrustConfiguration("a.test", "b.test"));
        assertTrue(ext.isSameTrustConfiguration("a.test", "a.test"));
        assertTrue(ext.checkServerTrusted(new X509Certificate[1], new byte[2],
                new byte[5], "RSA", "valid.test").isEmpty());
        assertEquals("RSA valid.test", provider.checked);
    }
}
