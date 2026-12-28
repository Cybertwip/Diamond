// SPDX-License-Identifier: GPL-3.0-only
package android.net;

import android.os.Parcel;
import java.net.Inet4Address;
import java.net.Inet6Address;
import java.net.InetAddress;
import java.util.Arrays;
import java.util.Collections;
import junit.framework.TestCase;

public class LinkPropertiesTest extends TestCase {
	@Override protected void setUp() {
		String lib = System.getProperty("atl.activity.native");
		if (lib != null) System.load(lib);
	}

	public void testPrivateDnsCopyParcelAndClear() throws Exception {
		Inet4Address v4 = (Inet4Address)InetAddress.getByAddress(new byte[]{(byte)192, 0, 2, 1});
		byte[] bytes = new byte[16];
		bytes[0] = (byte)0xfe;
		bytes[1] = (byte)0x80;
		bytes[15] = 1;
		Inet6Address v6 = Inet6Address.getByAddress(null, bytes, 7);
		LinkProperties link = new LinkProperties();
		link.setInterfaceName("eth0");
		link.setUsePrivateDns(true);
		link.setPrivateDnsServerName("dns.example");
		link.setDnsServers(Arrays.asList(v4, v6, v4, null));
		link.setDnsServers(link.getDnsServers());
		link.setValidatedPrivateDnsServers(Collections.singletonList(v6));
		link.setDhcpServerAddress(v4);
		link.setTcpBufferSizes("1,2,3,4,5,6");
		link.setHttpProxy(ProxyInfo.buildDirectProxy("proxy.example", 8080));
		assertTrue(link.addPcscfServer(v4));
		assertFalse(link.addPcscfServer(v4));
		LinkProperties copy = new LinkProperties(link);
		assertEquals(v4, copy.getDhcpServerAddress());
		copy.setDnsServers(Arrays.asList(v6, v4));
		assertEquals(link, copy);
		assertEquals(link.hashCode(), copy.hashCode());
		Parcel parcel = Parcel.obtain();
		try {
			link.writeToParcel(parcel, 0);
			parcel.writeInt(97);
			parcel.setDataPosition(0);
			LinkProperties restored = LinkProperties.CREATOR.createFromParcel(parcel);
			assertEquals(97, parcel.readInt());
			assertEquals(link, restored);
			assertEquals(Arrays.asList(v4, v6), restored.getDnsServers());
			assertEquals(7, ((Inet6Address)restored.getValidatedPrivateDnsServers().get(0)).getScopeId());
			assertTrue(restored.isPrivateDnsActive());
			assertEquals("dns.example", restored.getPrivateDnsServerName());
			assertEquals(Collections.singletonList(v4), restored.getPcscfServers());
			assertEquals("1,2,3,4,5,6", restored.getTcpBufferSizes());
			assertEquals(8080, restored.getHttpProxy().getPort());
		} finally { parcel.recycle(); }
		link.clear();
		assertEquals(new LinkProperties(), link);
		assertFalse(link.isPrivateDnsActive());
		assertNull(link.getPrivateDnsServerName());
		assertTrue(copy.removePcscfServer(v4));
		assertTrue(copy.isPrivateDnsActive());
	}

	private static void restoreProperty(String key, String value) {
		if (value == null) System.clearProperty(key);
		else System.setProperty(key, value);
	}

	@SuppressWarnings("deprecation")
	public void testHostProxyAndExclusions() {
		String host = System.getProperty("http.proxyHost");
		String port = System.getProperty("http.proxyPort");
		String exclusions = System.getProperty("http.nonProxyHosts");
		try {
			System.setProperty("http.proxyHost", "proxy.example");
			System.setProperty("http.proxyPort", "8080");
			System.setProperty("http.nonProxyHosts", "localhost|*.example");
			ConnectivityManager manager = new ConnectivityManager();
			ProxyInfo info = manager.getDefaultProxy();
			assertEquals("proxy.example", info.getHost());
			assertEquals(8080, info.getPort());
			assertEquals(info.getHost(), Proxy.getHost(null));
			assertEquals(info.getPort(), Proxy.getPort(null));
			info.getExclusionList()[0] = "changed";
			assertTrue(Arrays.equals(new String[]{"localhost", "*.example"}, info.getExclusionList()));
			ProxyInfo plain = ProxyInfo.buildDirectProxy("proxy.example", 8080);
			assertFalse(plain.equals(info));
			assertFalse(info.equals(plain));
			System.setProperty("http.proxyPort", "65536");
			assertNull(manager.getDefaultProxy());
			System.clearProperty("http.proxyPort");
			assertEquals(80, manager.getDefaultProxy().getPort());
			System.clearProperty("http.proxyHost");
			assertNull(manager.getDefaultProxy());
		} finally {
			restoreProperty("http.proxyHost", host);
			restoreProperty("http.proxyPort", port);
			restoreProperty("http.nonProxyHosts", exclusions);
		}
	}

	public void testCellularSpecifierAndSubscription() {
		NetworkRequest request = new NetworkRequest.Builder()
				.addTransportType(NetworkCapabilities.TRANSPORT_CELLULAR)
				.setSubscriptionIds(Collections.singleton(4))
				.setNetworkSpecifier(new TelephonyNetworkSpecifier(4)).build();
		assertEquals(Collections.singleton(4), request.getSubscriptionIds());
		NetworkCapabilities actual = new NetworkCapabilities()
				.addTransportType(NetworkCapabilities.TRANSPORT_CELLULAR)
				.setSubscriptionIds(Collections.singleton(4));
		assertFalse(request.canBeSatisfiedBy(actual));
		assertFalse(request.canBeSatisfiedBy(actual.setNetworkSpecifier(new TelephonyNetworkSpecifier(3))));
		assertTrue(request.canBeSatisfiedBy(actual.setNetworkSpecifier(new TelephonyNetworkSpecifier(4))));
		assertFalse(request.canBeSatisfiedBy(actual.setSubscriptionIds(Collections.singleton(3))));
	}
}
