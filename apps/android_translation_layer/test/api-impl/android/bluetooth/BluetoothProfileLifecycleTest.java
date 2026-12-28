// SPDX-License-Identifier: GPL-3.0-only
package android.bluetooth;

import android.os.IBinder;
import android.os.ParcelFileDescriptor;
import com.android.bluetooth.btservice.BluetoothSocketManager;
import java.io.IOException;
import java.lang.reflect.Constructor;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import junit.framework.TestCase;

public class BluetoothProfileLifecycleTest extends TestCase {
    public void testConnectionTracksPowerAndClose() {
        List<String> calls = new ArrayList<>();
        BluetoothProfile proxy = new BluetoothProfile() {
            public List<BluetoothDevice> getConnectedDevices() { return Collections.emptyList(); }
            public List<BluetoothDevice> getDevicesMatchingConnectionStates(int[] states) { return Collections.emptyList(); }
            public int getConnectionState(BluetoothDevice device) { return STATE_DISCONNECTED; }
            public BluetoothAdapter getAdapter() { return null; }
            public void onServiceConnected(IBinder binder) { calls.add("attach"); }
            public void onServiceDisconnected() { calls.add("detach"); }
        };
        BluetoothAdapter.ProfileConnection connection = new BluetoothAdapter.ProfileConnection(
                BluetoothProfile.A2DP, proxy, new BluetoothProfile.ServiceListener() {
                    public void onServiceConnected(int id, BluetoothProfile profile) {
                        assertSame(proxy, profile);
                        assertEquals(BluetoothProfile.A2DP, id);
                        calls.add("up");
                    }
                    public void onServiceDisconnected(int id) {
                        assertEquals(BluetoothProfile.A2DP, id);
                        calls.add("down");
                    }
                });
        connection.update(BluetoothAdapter.STATE_OFF);
        connection.update(BluetoothAdapter.STATE_TURNING_ON);
        connection.update(BluetoothAdapter.STATE_ON);
        connection.update(BluetoothAdapter.STATE_ON);
        connection.update(BluetoothAdapter.STATE_OFF);
        connection.update(BluetoothAdapter.STATE_ON);
        connection.close();
        connection.close();
        connection.update(BluetoothAdapter.STATE_ON);
        assertEquals(Arrays.asList("attach", "up", "detach", "down", "attach", "up", "detach"), calls);
    }

    public void testAcceptDescriptorAlreadyConnectedWithoutOutgoingChannel() throws Exception {
        Constructor<BluetoothSocketManager.Connection> ctor = BluetoothSocketManager.Connection.class
                .getDeclaredConstructor(String.class, ParcelFileDescriptor.class);
        ctor.setAccessible(true);
        ParcelFileDescriptor[] pair = ParcelFileDescriptor.createSocketPair();
        try (ParcelFileDescriptor received = pair[0]; ParcelFileDescriptor peer = pair[1]) {
            BluetoothSocketManager.Connection c = ctor.newInstance("01:23:45:67:89:AB", received);
            BluetoothSocket socket = new BluetoothSocket(null, BluetoothSocket.TYPE_RFCOMM, c);
            try {
                assertTrue(socket.isConnected());
                socket.getOutputStream().write(43);
                socket.getOutputStream().flush();
                byte[] buf = new byte[1];
                assertEquals(1, android.system.Os.read(peer.getFileDescriptor(), buf, 0, 1));
                assertEquals(43, buf[0]);
            } finally {
                socket.close();
            }
            assertFalse(socket.isConnected());
            try { socket.getOutputStream().flush(); fail(); } catch (IOException expected) {}
        }
        try {
            new BluetoothSocket(null, BluetoothSocket.TYPE_RFCOMM, true, true, -1, null);
            fail();
        } catch (IllegalArgumentException expected) {}
    }
}
