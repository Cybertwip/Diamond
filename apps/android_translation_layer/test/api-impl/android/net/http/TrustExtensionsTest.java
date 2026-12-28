// SPDX-License-Identifier: GPL-3.0-only
package android.net.http;

import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Collections;
import java.util.List;
import javax.net.ssl.X509TrustManager;
import junit.framework.TestCase;

public class TrustExtensionsTest extends TestCase {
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
