package android.net;

/** Android profile metadata. No VPN credentials are stored by the host. */
public abstract class PlatformVpnProfile {
    private final int type;
    private final boolean excludeLocalRoutes;
    private final boolean requiresValidation;

    PlatformVpnProfile(int type, boolean excludeLocalRoutes, boolean requiresValidation) {
        this.type = type;
        this.excludeLocalRoutes = excludeLocalRoutes;
        this.requiresValidation = requiresValidation;
    }

    public final boolean areLocalRoutesExcluded() { return excludeLocalRoutes; }
    public final int getType() { return type; }
    public final boolean isInternetValidationRequired() { return requiresValidation; }

    public final String getTypeString() {
        switch (type) {
            case TYPE_IKEV2_IPSEC_USER_PASS: return "IKEv2/IPsec Username/Password";
            case TYPE_IKEV2_IPSEC_PSK: return "IKEv2/IPsec Preshared key";
            case TYPE_IKEV2_IPSEC_RSA: return "IKEv2/IPsec RSA Digital Signature";
            default: return "Unknown VPN profile type";
        }
    }
    public static final int TYPE_IKEV2_IPSEC_PSK = 7; // 0x7;
    public static final int TYPE_IKEV2_IPSEC_RSA = 8; // 0x8;
    public static final int TYPE_IKEV2_IPSEC_USER_PASS = 6; // 0x6;
}
