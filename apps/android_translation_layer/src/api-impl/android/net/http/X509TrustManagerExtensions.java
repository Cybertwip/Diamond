package android.net.http;

import java.io.IOException;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.security.cert.Certificate;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Collections;
import java.util.Enumeration;
import java.util.List;
import java.util.Objects;
import javax.net.ssl.X509TrustManager;

/** Android's hostname-aware trust-manager contract. Diamond's wolfJSSE
 * provider implements the three-argument method directly. */
public class X509TrustManagerExtensions {
    private final X509TrustManager mTrustManager;
    private final Method mCheckServerTrusted;
    private final Method mCheckWithStatus;
    private final Method mSameConfiguration;

    public X509TrustManagerExtensions(X509TrustManager tm) {
        mTrustManager = Objects.requireNonNull(tm);
        mCheckServerTrusted = lookup("checkServerTrusted", X509Certificate[].class, String.class, String.class);
        if (mCheckServerTrusted == null) {
            throw new IllegalArgumentException("Required method checkServerTrusted(X509Certificate[], String, String) missing");
        }
        mCheckWithStatus = lookup("checkServerTrusted", X509Certificate[].class, byte[].class,
                byte[].class, String.class, String.class);
        mSameConfiguration = lookup("isSameTrustConfiguration", String.class, String.class);
    }

    private Method lookup(String name, Class<?>... params) {
        try {
            return mTrustManager.getClass().getMethod(name, params);
        } catch (NoSuchMethodException e) {
            return null;
        }
    }

    public List<X509Certificate> checkServerTrusted(X509Certificate[] chain, String authType, String host)
            throws CertificateException {
        return check(mCheckServerTrusted, chain, authType, host);
    }

    public List<X509Certificate> checkServerTrusted(X509Certificate[] chain, byte[] ocspData, byte[] tlsSctData,
            String authType, String host) throws CertificateException {
        if (mCheckWithStatus == null) {
            throw new IllegalArgumentException("Required method checkServerTrusted(X509Certificate[], byte[], byte[], String, String) missing");
        }
        return check(mCheckWithStatus, chain, ocspData, tlsSctData, authType, host);
    }

    @SuppressWarnings("unchecked")
    private List<X509Certificate> check(Method method, Object... args) throws CertificateException {
        try {
            List<X509Certificate> result = (List<X509Certificate>) method.invoke(mTrustManager, args);
            return result != null ? result : Collections.<X509Certificate>emptyList();
        } catch (IllegalAccessException e) {
            throw new CertificateException("Failed to call checkServerTrusted", e);
        } catch (InvocationTargetException e) {
            Throwable cause = e.getCause();
            if (cause instanceof CertificateException) throw (CertificateException) cause;
            if (cause instanceof RuntimeException) throw (RuntimeException) cause;
            throw new CertificateException("checkServerTrusted failed", cause);
        }
    }

    public boolean isSameTrustConfiguration(String hostname1, String hostname2) {
        if (mSameConfiguration == null) return true;
        try {
            return (Boolean) mSameConfiguration.invoke(mTrustManager, hostname1, hostname2);
        } catch (IllegalAccessException e) {
            throw new RuntimeException("Failed to call isSameTrustConfiguration", e);
        } catch (InvocationTargetException e) {
            Throwable cause = e.getCause();
            if (cause instanceof RuntimeException) throw (RuntimeException) cause;
            throw new RuntimeException("isSameTrustConfiguration failed", cause);
        }
    }

    public boolean isUserAddedCertificate(X509Certificate cert) {
        Objects.requireNonNull(cert);
        // The bundled system CA file and arbitrary application KeyStores are
        // not user-installed Android CAs. Only an AndroidCAStore provider
        // distinguishes these aliases.
        try {
            KeyStore store = KeyStore.getInstance("AndroidCAStore");
            store.load(null, null);
            for (Enumeration<String> names = store.aliases(); names.hasMoreElements();) {
                String alias = names.nextElement();
                if (!alias.startsWith("user:")) continue;
                Certificate entry = store.getCertificate(alias);
                if (entry instanceof X509Certificate
                        && cert.getSubjectX500Principal().equals(((X509Certificate) entry).getSubjectX500Principal())
                        && cert.getPublicKey().equals(entry.getPublicKey())) return true;
            }
        } catch (GeneralSecurityException | IOException ignored) {
            // No AndroidCAStore on a standard Diamond image.
        }
        return false;
    }
}
