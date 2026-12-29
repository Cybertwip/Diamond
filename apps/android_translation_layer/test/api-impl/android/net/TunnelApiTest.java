// SPDX-License-Identifier: GPL-3.0-only
package android.net;

import android.content.ContextWrapper;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.Socket;
import java.util.ArrayList;
import junit.framework.TestCase;

public class TunnelApiTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
	}

	public void testIpSecAlgorithmRegistry() {
		java.util.Set<String> supported = IpSecAlgorithm.getSupportedAlgorithms();
		assertTrue(supported.contains(IpSecAlgorithm.CRYPT_AES_CBC));
		assertTrue(supported.contains(IpSecAlgorithm.AUTH_CRYPT_AES_GCM));
		assertFalse(supported.contains(IpSecAlgorithm.CRYPT_NULL));
		try { supported.clear(); fail(); } catch (UnsupportedOperationException expected) {}
		assertEquals(IpSecAlgorithm.CRYPT_AES_CBC,
		    new IpSecAlgorithm(IpSecAlgorithm.CRYPT_AES_CBC, new byte[16]).getName());
	}

	public void testVpnMetadataAndConsent() {
		PlatformVpnProfile profile = new PlatformVpnProfile(PlatformVpnProfile.TYPE_IKEV2_IPSEC_PSK, true, false) {};
		assertEquals(7, profile.getType());
		assertTrue(profile.areLocalRoutesExcluded());
		assertFalse(profile.isInternetValidationRequired());
		assertEquals("IKEv2/IPsec Preshared key", profile.getTypeString());
		VpnManager manager = new VpnManager();
		assertNull(manager.getProvisionedVpnProfileState());
		assertNotNull(manager.provisionVpnProfile(profile));
		assertEquals(VpnProfileState.STATE_DISCONNECTED, manager.getProvisionedVpnProfileState().getState());
		try { manager.startProvisionedVpnProfileSession(); fail(); } catch (SecurityException expected) {}
		manager.stopProvisionedVpnProfile();
		manager.deleteProvisionedVpnProfile();
		try { manager.startProvisionedVpnProfileSession(); fail(); } catch (IllegalStateException expected) {}
	}

	public void testNoSpiAllocationWithoutAService() throws Exception {
		IpSecManager manager = new IpSecManager();
		InetAddress address = InetAddress.getByAddress(new byte[]{(byte)192, 0, 2, 72});
		for (int spi : new int[]{0, 1, 255}) {
			try { manager.allocateSecurityParameterIndex(address, spi); fail(); }
			catch (IllegalArgumentException expected) {}
		}
		try { manager.allocateSecurityParameterIndex(address, 256); fail(); }
		catch (IpSecManager.ResourceUnavailableException expected) {}
		try { manager.allocateSecurityParameterIndex(address); fail(); }
		catch (IpSecManager.ResourceUnavailableException expected) {}
		assertEquals(8080, new IpSecManager.SpiUnavailableException("reserved", 8080).getSpi());
		try { manager.openUdpEncapsulationSocket(0); fail(); } catch (IllegalArgumentException expected) {}
		try { manager.openUdpEncapsulationSocket(65536); fail(); } catch (IllegalArgumentException expected) {}
	}

	public void testUdpEncapsulationAndOffloadErrors() throws Exception {
		IpSecManager manager = new IpSecManager();
		IpSecManager.UdpEncapsulationSocket socket;
		try {
			socket = manager.openUdpEncapsulationSocket();
		} catch (IpSecManager.ResourceUnavailableException unavailable) {
			// Older kernels and user-mode emulation may lack UDP_ENCAP.
			assertNotNull(unavailable.getMessage());
			return;
		}
		ArrayList<Runnable> queued = new ArrayList<>();
		ArrayList<Integer> errors = new ArrayList<>();
		InetAddress address = InetAddress.getByAddress(new byte[]{(byte)192, 0, 2, 7});
		try (IpSecManager.UdpEncapsulationSocket close = socket;
		     SocketKeepalive keepalive = new ConnectivityManager().createSocketKeepalive(
		         new Network(), socket, address, address, queued::add, new SocketKeepalive.Callback() {
			         @Override public void onError(int code) { errors.add(code); }
		         })) {
			assertTrue(socket.getFileDescriptor().valid());
			assertTrue(socket.getPort() > 0);
			keepalive.start(1);
			queued.remove(0).run();
			assertEquals(SocketKeepalive.ERROR_INVALID_INTERVAL, errors.get(0).intValue());
			keepalive.start(20);
			queued.remove(0).run();
			assertEquals(SocketKeepalive.ERROR_UNSUPPORTED, errors.get(1).intValue());
			keepalive.start(10);
			keepalive.stop();
			queued.remove(0).run();
			assertEquals(2, errors.size());
		}
		assertNull(socket.getFileDescriptor());
		socket.close();
		IpSecTransform.Builder builder = new IpSecTransform.Builder(new ContextWrapper(null));
		try { builder.setIpv4Encapsulation(socket, 4500); fail(); }
		catch (IllegalArgumentException expected) {}
	}
}
