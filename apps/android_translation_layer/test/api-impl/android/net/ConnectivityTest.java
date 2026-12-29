// SPDX-License-Identifier: GPL-3.0-only
package android.net;

import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.Parcel;
import java.util.Arrays;
import java.util.HashSet;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import junit.framework.TestCase;

public class ConnectivityTest extends TestCase {
	private HandlerThread client;
	private Handler handler;
	private Source source;
	private ConnectivityManager.Tracker tracker;

	public void testUnmanagedNetworkPowerState() {
		ConnectivityManager manager = new ConnectivityManager();
		ConnectivityManager.OnNetworkActiveListener listener = () -> fail("Unexpected radio transition");
		manager.addDefaultNetworkActiveListener(listener);
		assertTrue(manager.isDefaultNetworkActive());
		manager.removeDefaultNetworkActiveListener(listener);
		try { manager.removeDefaultNetworkActiveListener(listener); fail(); }
		catch (IllegalArgumentException expected) {}
	}

	private static void await(CountDownLatch done) {
		try {
			assertTrue("timed out waiting for callback", done.await(5, TimeUnit.SECONDS));
		} catch (InterruptedException e) {
			throw new AssertionError(e);
		}
	}

	private static class Source extends ConnectivityManager.Host {
		boolean online = true, metered;
		int probes, scans, broadcasts;
		String iface = "wlan0";
		java.net.InetAddress dns;
		CountDownLatch blocked = new CountDownLatch(1), release = new CountDownLatch(0);
		Thread probeThread;
		@Override boolean available() {
			probes++;
			probeThread = Thread.currentThread();
			blocked.countDown();
			await(release);
			return online;
		}
		@Override NetworkCapabilities capabilities() {
			return ConnectivityManager.wifiCapabilities(metered);
		}
		@Override LinkProperties properties() {
			scans++;
			LinkProperties link = new LinkProperties();
			link.setInterfaceName(iface);
			if (dns != null) link.setDnsServers(java.util.Collections.singletonList(dns));
			return link;
		}
		@Override void broadcast(boolean online) { broadcasts++; }
	}

	private static class Observer extends ConnectivityManager.NetworkCallback {
		String events = "";
		Thread callbackThread;
		NetworkCapabilities caps;
		LinkProperties link;
		final CountDownLatch unavailable = new CountDownLatch(1);
		@Override public void onAvailable(Network network) {
			callbackThread = Thread.currentThread();
			events += "A";
		}
		@Override public void onCapabilitiesChanged(Network network, NetworkCapabilities caps) {
			events += "C";
			this.caps = caps;
		}
		@Override public void onLinkPropertiesChanged(Network network, LinkProperties link) {
			events += "L";
			this.link = link;
		}
		@Override public void onBlockedStatusChanged(Network network, boolean blocked) { events += blocked ? "B" : "U"; }
		@Override public void onLost(Network network) { events += "X"; }
		@Override public void onUnavailable() { events += "T"; unavailable.countDown(); }
	}

	@Override protected void setUp() {
		String lib = System.getProperty("atl.activity.native");
		if (lib != null) System.load(lib);
		if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
		client = new HandlerThread("test-network-client");
		client.start();
		handler = new Handler(client.getLooper());
		source = new Source();
		tracker = new ConnectivityManager.Tracker(source);
	}

	@Override protected void tearDown() throws Exception {
		source.release.countDown();
		client.quit();
		client.join(5000);
	}

	private static void flush(Handler target) {
		CountDownLatch done = new CountDownLatch(1);
		assertTrue(target.post(done::countDown));
		await(done);
	}

	private void drain() {
		flush(ConnectivityManager.getConnectivityThreadHandler());
		flush(handler);
	}

	public void testDetailedStatesAndTransportIdentity() {
		NetworkInfo n = new NetworkInfo(ConnectivityManager.TYPE_ETHERNET, 17, "Ethernet", "LAN");
		assertEquals(NetworkInfo.State.UNKNOWN, n.getState());
		assertFalse(n.isAvailable());
		for (NetworkInfo.DetailedState d : NetworkInfo.DetailedState.values()) {
			n.setDetailedState(d, "why", "extra");
			assertSame(d, n.getDetailedState());
			assertEquals(17, n.getSubtype());
			assertEquals("LAN", n.getSubtypeName());
			assertEquals("Ethernet", n.getTypeName());
			assertEquals(ConnectivityManager.TYPE_ETHERNET, n.getType());
			switch (d) {
				case CONNECTING: case AUTHENTICATING: case OBTAINING_IPADDR:
				case VERIFYING_POOR_LINK: case CAPTIVE_PORTAL_CHECK:
					assertTrue(n.isConnectedOrConnecting());
					assertFalse(n.isConnected());
					break;
				case CONNECTED: assertTrue(n.isConnected()); break;
				case SUSPENDED: assertSame(NetworkInfo.State.SUSPENDED, n.getState()); break;
				case DISCONNECTING: assertSame(NetworkInfo.State.DISCONNECTING, n.getState()); break;
				default: assertSame(NetworkInfo.State.DISCONNECTED, n.getState());
			}
		}
		assertEquals(ConnectivityManager.TYPE_WIFI, new NetworkInfo(false).getType());
		try {
			new NetworkInfo(-1, 0, "", "");
			fail();
		} catch (IllegalArgumentException expected) {}
	}

	public void testInfoCopyParcelAndFlags() {
		NetworkInfo n = new NetworkInfo(true);
		n.setSubtype(9, "original");
		n.setDetailedState(NetworkInfo.DetailedState.AUTHENTICATING, "retry", "ssid");
		n.setFailover(true);
		n.setRoaming(true);
		NetworkInfo snapshot = new NetworkInfo(n);
		n.setDetailedState(NetworkInfo.DetailedState.CONNECTED, null, null);
		assertNull(n.getReason());
		assertNull(n.getExtraInfo());
		Parcel parcel = Parcel.obtain();
		try {
			snapshot.writeToParcel(parcel, 0);
			parcel.writeInt(65);
			parcel.setDataPosition(0);
			NetworkInfo copy = NetworkInfo.CREATOR.createFromParcel(parcel);
			assertEquals(65, parcel.readInt());
			assertEquals(NetworkInfo.DetailedState.AUTHENTICATING, copy.getDetailedState());
			assertTrue(copy.isAvailable() && copy.isRoaming() && copy.isFailover());
			assertEquals(9, copy.getSubtype());
			assertEquals("original", copy.getSubtypeName());
			assertEquals("retry", copy.getReason());
			assertEquals("ssid", copy.getExtraInfo());
		} finally { parcel.recycle(); }
	}

	public void testCapabilitiesCopiesAndEnterpriseIdentifiers() {
		NetworkCapabilities nc = new NetworkCapabilities();
		assertFalse(nc.hasEnterpriseId(1));
		nc.addCapability(NetworkCapabilities.NET_CAPABILITY_ENTERPRISE);
		assertTrue(nc.hasEnterpriseId(1));
		assertTrue(Arrays.equals(new int[]{1}, nc.getEnterpriseIds()));
		nc.addEnterpriseId(2).addEnterpriseId(4).addEnterpriseId(2).setOwnerUid(5021);
		nc.setSubscriptionIds(new HashSet<>(Arrays.asList(17, 23)));
		assertFalse(nc.hasEnterpriseId(1));
		assertFalse(nc.hasEnterpriseId(34));
		assertTrue(Arrays.equals(new int[]{2, 4}, nc.getEnterpriseIds()));
		try { nc.addEnterpriseId(6); fail(); } catch (IllegalArgumentException expected) {}
		Parcel parcel = Parcel.obtain();
		try {
			nc.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			NetworkCapabilities copy = NetworkCapabilities.CREATOR.createFromParcel(parcel);
			assertEquals(nc, copy);
			assertEquals(nc.hashCode(), copy.hashCode());
			assertEquals(5021, copy.getOwnerUid());
			assertTrue(copy.hasEnterpriseId(2));
			assertTrue(copy.getSubscriptionIds().contains(17));
			nc.clearAll();
			assertEquals(-1, nc.getOwnerUid());
			assertTrue(nc.getSubscriptionIds().isEmpty());
			assertFalse(nc.hasEnterpriseId(2));
			assertTrue(copy.hasEnterpriseId(4));
		} finally { parcel.recycle(); }
	}

	public void testRequestFilteringAndImmutableSnapshots() {
		HashSet<Integer> ids = new HashSet<>(Arrays.asList(2, 3));
		NetworkRequest request = new NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
				.setSubscriptionIds(ids).setSignalStrength(-55).build();
		ids.clear();
		NetworkCapabilities actual = ConnectivityManager.wifiCapabilities(false);
		assertFalse(request.canBeSatisfiedBy(actual));
		actual.setSignalStrength(-43).setSubscriptionIds(new HashSet<>(Arrays.asList(3, 4)));
		assertTrue(request.canBeSatisfiedBy(actual));
		actual.setSignalStrength(-75);
		assertFalse(request.canBeSatisfiedBy(actual));
		NetworkCapabilities wanted = new NetworkCapabilities().setLinkDownstreamBandwidthKbps(2000);
		assertFalse(wanted.satisfiedByNetworkCapabilities(actual));
		assertTrue(wanted.satisfiedByNetworkCapabilities(actual.setLinkDownstreamBandwidthKbps(2000)));
	}

	public void testRequestUidScopeAndOwnership() {
		int uid = android.os.Process.myUid();
		NetworkCapabilities other = new NetworkCapabilities().setSingleUid(uid + 1);
		NetworkRequest.Builder builder = new NetworkRequest.Builder();
		NetworkRequest app = builder.build();
		NetworkRequest any = builder.setIncludeOtherUidNetworks(true).build();
		assertFalse(app.canBeSatisfiedBy(other));
		assertTrue(any.canBeSatisfiedBy(other));
		assertFalse(any.equals(app));
		assertEquals(app, builder.setIncludeOtherUidNetworks(false).build());
		assertTrue(new NetworkRequest.Builder(app).clearCapabilities().build().canBeSatisfiedBy(other));
		assertTrue(app.canBeSatisfiedBy(other.setOwnerUid(uid)));
		assertFalse(other.appliesToUid(uid));
		assertTrue(app.canBeSatisfiedBy(new NetworkCapabilities()));

		Parcel parcel = Parcel.obtain();
		try {
			app.writeToParcel(parcel, 0);
			any.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			NetworkRequest copy = NetworkRequest.CREATOR.createFromParcel(parcel);
			assertEquals(app, copy);
			assertEquals(app.hashCode(), copy.hashCode());
			assertFalse(copy.canBeSatisfiedBy(other.setOwnerUid(-1)));
			assertEquals(any, NetworkRequest.CREATOR.createFromParcel(parcel));
			assertEquals(0, parcel.dataAvail());
		} finally {
			parcel.recycle();
		}
	}

	public void testUidRangeCoverageAndCopies() {
		HashSet<android.util.Range<Integer>> ranges = new HashSet<>();
		ranges.add(new android.util.Range<>(10, 20));
		NetworkCapabilities network = new NetworkCapabilities().setUids(ranges);
		NetworkCapabilities copy = new NetworkCapabilities(network);
		ranges.clear();
		network.getUids().clear();
		assertTrue(network.appliesToUid(10));
		assertTrue(network.appliesToUid(20));
		assertFalse(network.appliesToUid(21));
		assertTrue(network.appliesToUidRange(new UidRange(12, 17)));
		assertFalse(network.appliesToUidRange(new UidRange(9, 17)));
		network.setUids(ranges);
		assertFalse(network.appliesToUid(10));
		assertTrue(copy.appliesToUid(10));
		assertFalse(copy.satisfiedByNetworkCapabilities(network));
		assertTrue(copy.satisfiedByNetworkCapabilities(network.setUids(null)));
	}

	public void testNoBackgroundPolicyOrWatchlist() {
		ConnectivityManager manager = new ConnectivityManager();
		assertEquals(ConnectivityManager.RESTRICT_BACKGROUND_STATUS_DISABLED, manager.getRestrictBackgroundStatus());
		assertNull(manager.getNetworkWatchlistConfigHash());
	}

	public void testUnpreparedVpn() {
		VpnService service = new VpnService();
		assertFalse(service.isAlwaysOn());
		assertFalse(service.isLockdownEnabled());
		assertFalse(service.setUnderlyingNetworks(null));
		assertFalse(service.setUnderlyingNetworks(new Network[] {new Network()}));
		assertNotNull(VpnService.prepare(service));
		assertNull(service.new Builder().setSession("test").establish());
	}

	@SuppressWarnings("deprecation")
	public void testLegacySpecifiers() {
		NetworkRequest.Builder b = new NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_ETHERNET);
		NetworkRequest n = b.setNetworkSpecifier("eth0").build();
		assertEquals("eth0", ((EthernetNetworkSpecifier)n.getNetworkSpecifier()).getInterfaceName());
		assertNull(b.setNetworkSpecifier("").build().getNetworkSpecifier());
		n = new NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_CELLULAR).setNetworkSpecifier("7").build();
		assertEquals(7, ((TelephonyNetworkSpecifier)n.getNetworkSpecifier()).getSubscriptionId());
	}

	public void testSlowFirstProbeDoesNotBlockRegistrationAndCallbacksShareScan() {
		source.release = new CountDownLatch(1);
		Observer a = new Observer(), b = new Observer();
		try {
			tracker.register(null, a, null, handler, 0);
			await(source.blocked);
			assertNotSame(Thread.currentThread(), source.probeThread);
			assertNotSame(client, source.probeThread);
			tracker.register(null, b, null, handler, 0);
			flush(handler);
			assertEquals("", a.events);
		} finally { source.release.countDown(); }
		drain();
		assertEquals(1, source.probes);
		assertEquals(1, source.scans);
		assertSame(client, a.callbackThread);
		assertEquals("ACLU", a.events);
		assertEquals("ACLU", b.events);
		a.link.setInterfaceName("altered");
		a.caps.clearAll();
		assertEquals("wlan0", b.link.getInterfaceName());
		assertTrue(b.caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI));
	}

	public void testDnsOnlyChangeDeliveredOnce() throws Exception {
		Observer observer = new Observer();
		tracker.register(null, observer, null, handler, 0);
		drain();
		assertEquals("ACLU", observer.events);
		source.dns = java.net.InetAddress.getByAddress(new byte[] {(byte)192, 0, 2, 1});
		tracker.changed(true);
		tracker.changed(true);
		drain();
		assertEquals("ACLUL", observer.events);
		assertEquals(java.util.Collections.singletonList(source.dns), observer.link.getDnsServers());
		observer.link.setDnsServers(java.util.Collections.emptyList());
		tracker.changed(true);
		drain();
		assertEquals("ACLUL", observer.events);
	}

	public void testChangedMeteringAndLossAreOrdered() {
		Observer all = new Observer(), unmetered = new Observer();
		NetworkRequest r = new NetworkRequest.Builder().addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED).build();
		tracker.register(null, all, null, handler, 0);
		tracker.register(r, unmetered, null, handler, 0);
		drain();
		source.metered = true;
		tracker.changed(true);
		tracker.changed(true);
		drain();
		assertEquals("ACLUC", all.events);
		assertEquals("ACLUX", unmetered.events);
		source.iface = "wlan1";
		tracker.changed(true);
		drain();
		assertEquals("ACLUCL", all.events);
		assertEquals("wlan1", all.link.getInterfaceName());
		tracker.changed(false);
		tracker.changed(false);
		tracker.changed(true);
		drain();
		assertEquals("ACLUCLXACLU", all.events);
		assertEquals("ACLUX", unmetered.events);
		assertEquals(3, source.broadcasts);
	}

	public void testUnregisterDropsQueuedDeliveryAndAllowsReregistration() {
		CountDownLatch resume = new CountDownLatch(1);
		Observer a = new Observer();
		try {
			handler.post(() -> await(resume));
			tracker.register(null, a, null, handler, 0);
			flush(ConnectivityManager.getConnectivityThreadHandler());
			tracker.unregister(a, null);
		} finally { resume.countDown(); }
		drain();
		assertEquals("", a.events);
		tracker.register(null, a, null, handler, 0);
		drain();
		assertEquals("ACLU", a.events);
	}

	public void testTimedOutRequestCannotBeRevived() {
		source.online = false;
		Observer a = new Observer();
		tracker.register(null, a, null, handler, 40);
		await(a.unavailable);
		tracker.changed(true);
		drain();
		assertEquals("T", a.events);
	}

	public void testUnknownNetworkDoesNotTriggerHostProbe() {
		ConnectivityManager cm = new ConnectivityManager();
		assertNull(cm.getNetworkInfo(ConnectivityManager.TYPE_MOBILE));
		assertNull(cm.getNetworkInfo(new Network(207)));
		assertNull(cm.getNetworkCapabilities(new Network(207)));
		assertNull(cm.getLinkProperties(new Network(207)));
		assertFalse(cm.requestBandwidthUpdate(new Network(207)));
		try { new ConnectivityManager.NetworkCallback(7); fail(); } catch (IllegalArgumentException expected) {}
	}
}
