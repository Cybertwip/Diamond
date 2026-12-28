// SPDX-License-Identifier: GPL-3.0-only
package android.net;

import android.content.ContextWrapper;
import android.net.ConnectivityDiagnosticsManager.ConnectivityDiagnosticsCallback;
import android.net.ConnectivityDiagnosticsManager.ConnectivityReport;
import android.net.ConnectivityDiagnosticsManager.DataStallReport;
import android.os.Parcel;
import android.os.PersistableBundle;
import java.net.DatagramSocket;
import java.net.NoRouteToHostException;
import java.net.Socket;
import java.util.ArrayList;
import junit.framework.TestCase;

public class NetworkDiagnosticsTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
	}

	public void testReportRoundTrip() {
		LinkProperties link = new LinkProperties();
		link.setInterfaceName("wlan0");
		PersistableBundle info = new PersistableBundle();
		info.putInt("attempts", 3);
		NetworkCapabilities caps = ConnectivityManager.wifiCapabilities(false);
		ConnectivityReport report = new ConnectivityReport(new Network(), 9, link, caps, info);
		DataStallReport stall = new DataStallReport(new Network(), 10, 1, link, caps, info);
		info.clear();
		link.clear();
		caps.clearAll();
		assertEquals(3, report.getAdditionalInfo().getInt("attempts"));
		assertEquals(3, stall.getStallDetails().getInt("attempts"));
		Parcel p = Parcel.obtain();
		try {
			report.writeToParcel(p, 0);
			stall.writeToParcel(p, 0);
			p.writeInt(42);
			p.setDataPosition(0);
			ConnectivityReport copy = ConnectivityReport.CREATOR.createFromParcel(p);
			assertEquals(report, copy);
			assertEquals(report.hashCode(), copy.hashCode());
			assertEquals(stall, DataStallReport.CREATOR.createFromParcel(p));
			assertEquals(42, p.readInt());
		} finally { p.recycle(); }
	}

	public void testCaptivePortalForwardsDecisionsAfterParcel() {
		ArrayList<Integer> decisions = new ArrayList<>();
		CaptivePortal portal = new CaptivePortal(new android.os.Binder() {
			@Override protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) {
				assertEquals(android.os.IBinder.FIRST_CALL_TRANSACTION, code);
				data.enforceInterface("android.net.ICaptivePortal");
				decisions.add(data.readInt());
				reply.writeNoException();
				return true;
			}
		});
		Parcel parcel = Parcel.obtain();
		try {
			portal.writeToParcel(parcel, 0);
			parcel.setDataPosition(0);
			CaptivePortal copy = CaptivePortal.CREATOR.createFromParcel(parcel);
			copy.reportCaptivePortalDismissed();
			copy.ignoreNetwork();
			assertEquals(java.util.Arrays.asList(0, 1), decisions);
		} finally {
			parcel.recycle();
		}
	}

	public void testBoundFactoryRejectsMissingNetwork() throws Exception {
		Network host = new Network();
		assertSame(host.getSocketFactory(), host.getSocketFactory());
		try (Socket socket = host.getSocketFactory().createSocket()) {
			assertFalse(socket.isConnected());
			assertFalse(socket.isClosed());
		}
		try {
			new Network(999).getSocketFactory().createSocket();
			fail();
		} catch (NoRouteToHostException expected) {}
	}

	public void testFilteredReportsAndCancellation() {
		ConnectivityDiagnosticsManager manager = new ConnectivityDiagnosticsManager(new ContextWrapper(null));
		ArrayList<Runnable> pending = new ArrayList<>();
		ArrayList<Boolean> events = new ArrayList<>();
		ConnectivityDiagnosticsCallback callback = new ConnectivityDiagnosticsCallback() {
			@Override public void onNetworkConnectivityReported(Network network, boolean online) {
				events.add(online);
			}
		};
		NetworkRequest request = new NetworkRequest.Builder()
		    .addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED).build();
		try {
			manager.registerConnectivityDiagnosticsCallback(request, pending::add, callback);
			ConnectivityDiagnosticsManager.report(new Network(), ConnectivityManager.wifiCapabilities(true), true);
			assertTrue(pending.isEmpty());
			ConnectivityDiagnosticsManager.report(new Network(), ConnectivityManager.wifiCapabilities(false), false);
			pending.remove(0).run();
			assertEquals(Boolean.FALSE, events.get(0));
			ConnectivityDiagnosticsManager.report(new Network(), ConnectivityManager.wifiCapabilities(false), true);
			manager.unregisterConnectivityDiagnosticsCallback(callback);
			manager.registerConnectivityDiagnosticsCallback(request, pending::add, callback);
			pending.remove(0).run();
			assertEquals(1, events.size());
		} finally { manager.unregisterConnectivityDiagnosticsCallback(callback); }
	}

	public void testBindingChecksExistingSocketWithoutOwningIt() throws Exception {
		Network valid = new Network(), other = new Network(207);
		try (Socket socket = new Socket(); DatagramSocket datagram = new DatagramSocket(null)) {
			valid.bindSocket(socket);
			valid.bindSocket(datagram);
			try { other.bindSocket(socket); fail(); } catch (NoRouteToHostException expected) {}
			assertFalse(socket.isClosed());
			assertFalse(datagram.isClosed());
			socket.getReuseAddress();
			datagram.getReuseAddress();
		}
		ConnectivityManager manager = new ConnectivityManager();
		Network old = manager.getBoundNetworkForProcess();
		try {
			assertTrue(manager.bindProcessToNetwork(valid));
			assertFalse(manager.bindProcessToNetwork(other));
			assertEquals(valid, manager.getBoundNetworkForProcess());
		} finally { manager.bindProcessToNetwork(old); }
	}
}
