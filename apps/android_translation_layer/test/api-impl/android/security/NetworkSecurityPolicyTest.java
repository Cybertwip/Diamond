// SPDX-License-Identifier: GPL-3.0-only
package android.security;

import android.util.Xml;
import java.io.StringReader;
import junit.framework.TestCase;
import org.xmlpull.v1.XmlPullParser;
import org.xmlpull.v1.XmlPullParserException;

public class NetworkSecurityPolicyTest extends TestCase {
	private static NetworkSecurityPolicy.Policy fromXml(String contents) throws Exception {
		XmlPullParser xml = Xml.newPullParser();
		xml.setInput(new StringReader("<network-security-config>" + contents + "</network-security-config>"));
		NetworkSecurityPolicy.Policy policy = new NetworkSecurityPolicy.Policy(false);
		policy.read(xml);
		return policy;
	}

	public void testProcessPolicyAndDomainInheritance() throws Exception {
		NetworkSecurityPolicy api = NetworkSecurityPolicy.getInstance();
		assertSame(api, NetworkSecurityPolicy.getInstance());
		libcore.net.NetworkSecurityPolicy previous = libcore.net.NetworkSecurityPolicy.getInstance();
		try {
			libcore.net.NetworkSecurityPolicy.setInstance(new NetworkSecurityPolicy.Policy(true));
			assertTrue(api.isCleartextTrafficPermitted());
			assertTrue(api.isCleartextTrafficPermitted("host.test"));
			assertFalse(api.isCertificateTransparencyVerificationRequired("host.test"));
			assertEquals(NetworkSecurityPolicy.DOMAIN_ENCRYPTION_SETTING_UNKNOWN,
			    api.getDomainEncryptionMode("host.test"));

			libcore.net.NetworkSecurityPolicy.setInstance(fromXml(
			    "<domain-config cleartextTrafficPermitted='false'>"
			    + "<domain includeSubdomains='true'>Example.Test</domain>"
			    + "<domain-config cleartextTrafficPermitted='true'><domain>dev.example.test</domain></domain-config>"
			    + "<certificateTransparency enabled='true'/>"
			    + "</domain-config>"
			    + "<base-config cleartextTrafficPermitted='true'/>"));
			assertFalse(api.isCleartextTrafficPermitted());
			assertFalse(api.isCleartextTrafficPermitted("EXAMPLE.test."));
			assertFalse(api.isCleartextTrafficPermitted("host.dev.example.test"));
			assertTrue(api.isCleartextTrafficPermitted("dev.example.test"));
			assertTrue(api.isCleartextTrafficPermitted("otherexample.test"));
			assertTrue(api.isCertificateTransparencyVerificationRequired("dev.example.test"));
			assertFalse(api.isCertificateTransparencyVerificationRequired("otherexample.test"));
			try { api.isCleartextTrafficPermitted(".example.test"); fail(); }
			catch (IllegalArgumentException expected) {}
		} finally {
			libcore.net.NetworkSecurityPolicy.setInstance(previous);
		}
	}

	public void testInvalidConfigurationRejected() throws Exception {
		for (String invalid : new String[] {
				"<base-config/><base-config/>",
				"<base-config cleartextTrafficPermitted='unknown'/>",
				"<domain-config/>",
				"<domain-config><domain>test</domain><domain>Test</domain></domain-config>"}) {
			try { fromXml(invalid); fail(invalid); }
			catch (XmlPullParserException expected) {}
		}
	}
}
