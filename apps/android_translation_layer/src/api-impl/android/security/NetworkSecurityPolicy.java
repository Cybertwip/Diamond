package android.security;

import android.atl.ATLLoadedApp;
import android.content.pm.ApplicationInfo;
import android.content.res.XmlResourceParser;
import android.os.Build;
import com.android.internal.util.XmlUtils;
import java.io.IOException;
import java.util.HashMap;
import java.util.Locale;
import org.xmlpull.v1.XmlPullParser;
import org.xmlpull.v1.XmlPullParserException;

/* Share the process policy with libcore and its HTTP URL handler. */
public class NetworkSecurityPolicy {

	private static final NetworkSecurityPolicy INSTANCE = new NetworkSecurityPolicy();

	public static NetworkSecurityPolicy getInstance() {
		return INSTANCE;
	}

	public boolean isCleartextTrafficPermitted() {
		return libcore.net.NetworkSecurityPolicy.getInstance().isCleartextTrafficPermitted();
	}

	public boolean isCertificateTransparencyVerificationRequired(String hostname) {
		return libcore.net.NetworkSecurityPolicy.getInstance()
		    .isCertificateTransparencyVerificationRequired(hostname);
	}

	public boolean isCleartextTrafficPermitted(String hostname) {
		return libcore.net.NetworkSecurityPolicy.getInstance().isCleartextTrafficPermitted(hostname);
	}

	/* libcore NetworkSecurityPolicy domain encryption (ECH) modes. */
	public static final int DOMAIN_ENCRYPTION_SETTING_UNKNOWN = 0;
	public static final int DOMAIN_ENCRYPTION_DISABLED = 1;
	public static final int DOMAIN_ENCRYPTION_OPPORTUNISTIC = 2;
	public static final int DOMAIN_ENCRYPTION_STRICT = 3;
	public static final int DOMAIN_ENCRYPTION_FAIL_CLOSED = 4;

	/* The installed TLS provider has no ECH settings. */
	public int getDomainEncryptionMode(String hostname) {
		return DOMAIN_ENCRYPTION_SETTING_UNKNOWN;
	}

	/** @hide Called only for the primary package, never when inspecting another APK. */
	public static void install(ATLLoadedApp app) {
		ApplicationInfo info = app.pkg.applicationInfo;
		Policy policy;
		if (app.pkg.networkSecurityConfigRes == 0) {
			policy = new Policy((info.flags & ApplicationInfo.FLAG_USES_CLEARTEXT_TRAFFIC) != 0);
		} else {
			// A network security config takes precedence over usesCleartextTraffic.
			try (XmlResourceParser xml = app.default_resources.getXml(app.pkg.networkSecurityConfigRes)) {
				policy = new Policy(info.targetSdkVersion < Build.VERSION_CODES.P);
				policy.read(xml);
			} catch (IOException | XmlPullParserException e) {
				throw new IllegalArgumentException("Invalid network security configuration", e);
			}
		}
		libcore.net.NetworkSecurityPolicy.setInstance(policy);
	}

	// Keep the parent reference until parsing finishes. XML permits the base
	// after a domain, and a nested domain before its parent's CT setting.
	private static final class Rule {
		final Rule parent;
		Boolean cleartext;
		Boolean transparency;
		boolean includeSubdomains;

		Rule(Rule parent) { this.parent = parent; }
		boolean cleartext() {
			return cleartext != null ? cleartext : parent.cleartext();
		}
		boolean transparency() {
			return transparency != null ? transparency : parent.transparency();
		}
	}

	// Only cleartext and certificate transparency queries are handled here.
	// TLS chain validation remains with the platform trust manager.
	static final class Policy extends libcore.net.NetworkSecurityPolicy {
		private final Rule base = new Rule(null);
		private final HashMap<String, Rule> domains = new HashMap<>();

		Policy(boolean allowCleartext) {
			base.cleartext = allowCleartext;
			base.transparency = false;
		}

		void read(XmlPullParser xml) throws IOException, XmlPullParserException {
			XmlUtils.beginDocument(xml, "network-security-config");
			int depth = xml.getDepth();
			boolean hasBase = false;
			while (XmlUtils.nextElementWithin(xml, depth)) {
				switch (xml.getName()) {
					case "base-config":
						if (hasBase) throw new XmlPullParserException("Duplicate base-config");
						hasBase = true;
						readRule(xml, base);
						break;
					case "domain-config":
						readRule(xml, new Rule(base));
						break;
					default:
						XmlUtils.skipCurrentTag(xml);
				}
			}
		}

		private static boolean flag(XmlPullParser xml, String name) throws XmlPullParserException {
			String value = xml.getAttributeValue(null, name);
			if ("true".equalsIgnoreCase(value) || "1".equals(value)) return true;
			if ("false".equalsIgnoreCase(value) || "0".equals(value)) return false;
			throw new XmlPullParserException("Invalid " + name);
		}

		private void readRule(XmlPullParser xml, Rule rule) throws IOException, XmlPullParserException {
			int depth = xml.getDepth();
			if (xml.getAttributeValue(null, "cleartextTrafficPermitted") != null)
				rule.cleartext = flag(xml, "cleartextTrafficPermitted");
			boolean hasDomain = false;
			while (XmlUtils.nextElementWithin(xml, depth)) {
				switch (xml.getName()) {
					case "domain":
						if (rule == base) throw new XmlPullParserException("Domain in base-config");
						Rule domain = new Rule(rule);
						domain.includeSubdomains = xml.getAttributeValue(null, "includeSubdomains") != null
						    && flag(xml, "includeSubdomains");
						String name = xml.nextText().trim().toLowerCase(Locale.US);
						if (name.isEmpty() || name.startsWith(".") || domains.put(name, domain) != null)
							throw new XmlPullParserException("Invalid or duplicate domain " + name);
						hasDomain = true;
						break;
					case "domain-config":
						if (rule == base) throw new XmlPullParserException("Domain config in base-config");
						readRule(xml, new Rule(rule));
						break;
					case "certificateTransparency":
						rule.transparency = flag(xml, "enabled");
						XmlUtils.skipCurrentTag(xml);
						break;
					default:
						XmlUtils.skipCurrentTag(xml);
				}
			}
			if (rule != base && !hasDomain)
				throw new XmlPullParserException("Missing domain in domain-config");
		}

		private Rule match(String hostname) {
			if (hostname == null || hostname.isEmpty()) return base;
			if (hostname.startsWith(".")) throw new IllegalArgumentException("Invalid hostname");
			String host = hostname.toLowerCase(Locale.US);
			if (host.endsWith(".")) host = host.substring(0, host.length() - 1);
			for (int start = 0; ; ) {
				Rule rule = domains.get(host.substring(start));
				if (rule != null && (start == 0 || rule.includeSubdomains)) return rule;
				start = host.indexOf('.', start) + 1;
				if (start == 0) return base;
			}
		}

		@Override public boolean isCleartextTrafficPermitted() {
			if (!base.cleartext()) return false;
			for (Rule rule : domains.values()) if (!rule.cleartext()) return false;
			return true;
		}
		@Override public boolean isCleartextTrafficPermitted(String hostname) {
			return match(hostname).cleartext();
		}
		@Override public boolean isCertificateTransparencyVerificationRequired(String hostname) {
			return match(hostname).transparency();
		}
	}
}
