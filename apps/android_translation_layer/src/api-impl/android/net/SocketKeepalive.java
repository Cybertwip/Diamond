package android.net;

import java.net.Inet4Address;
import java.net.InetAddress;
import java.util.Objects;
import java.util.concurrent.Executor;

/** Validate and report keepalive requests on the supplied executor. The
 * desktop network backend does not expose hardware NAT-T offload. */
public abstract class SocketKeepalive implements AutoCloseable {
    private final Network network;
    private final android.os.ParcelFileDescriptor socket;
    private final InetAddress source, destination;
    private final Executor executor;
    private final Callback callback;
    private int generation;
    private boolean closed;

    SocketKeepalive(Network network, IpSecManager.UdpEncapsulationSocket socket, InetAddress source,
            InetAddress destination, Executor executor, Callback callback) {
        this.network = Objects.requireNonNull(network);
        this.source = Objects.requireNonNull(source);
        this.destination = Objects.requireNonNull(destination);
        this.executor = Objects.requireNonNull(executor);
        this.callback = Objects.requireNonNull(callback);
        java.io.FileDescriptor fd = Objects.requireNonNull(socket).getFileDescriptor();
        android.os.ParcelFileDescriptor duplicate = null;
        if (fd != null) {
            try {
                duplicate = android.os.ParcelFileDescriptor.dup(fd);
            } catch (java.io.IOException ignored) {
                // A closed descriptor is delivered through onError.
            }
        }
        this.socket = duplicate;
    }

    public final synchronized void close() {
        if (closed) return;
        closed = true;
        generation++;
        if (socket != null) libcore.io.IoUtils.closeQuietly(socket);
    }

    public final void start(int intervalSeconds) {
        int id;
        int error;
        synchronized (this) {
            if (closed) throw new IllegalStateException();
            id = ++generation;
            if (intervalSeconds < 10 || intervalSeconds > 3600) error = ERROR_INVALID_INTERVAL;
            else if (!network.isHostNetwork()) error = ERROR_INVALID_NETWORK;
            else if (socket == null || !socket.getFileDescriptor().valid()) error = ERROR_INVALID_SOCKET;
            else if (!(source instanceof Inet4Address) || !(destination instanceof Inet4Address))
                error = ERROR_INVALID_IP_ADDRESS;
            else error = ERROR_UNSUPPORTED;
        }
        executor.execute(() -> {
            synchronized (SocketKeepalive.this) {
                if (id != generation) return;
            }
            callback.onError(error);
        });
    }

    public final synchronized void stop() {
        generation++;
    }

    public static final int ERROR_HARDWARE_ERROR = -31; // 0xffffffe1;
    public static final int ERROR_INSUFFICIENT_RESOURCES = -32; // 0xffffffe0;
    public static final int ERROR_INVALID_INTERVAL = -24; // 0xffffffe8;
    public static final int ERROR_INVALID_IP_ADDRESS = -21; // 0xffffffeb;
    public static final int ERROR_INVALID_LENGTH = -23; // 0xffffffe9;
    public static final int ERROR_INVALID_NETWORK = -20; // 0xffffffec;
    public static final int ERROR_INVALID_PORT = -22; // 0xffffffea;
    public static final int ERROR_INVALID_SOCKET = -25; // 0xffffffe7;
    public static final int ERROR_SOCKET_NOT_IDLE = -26; // 0xffffffe6;
    public static final int ERROR_UNSUPPORTED = -30; // 0xffffffe2;

    public static class Callback {
        public Callback()  {}
        public void onDataReceived() {  }
        public void onError(int arg0) {  }
        public void onStarted() {  }
        public void onStopped() {  }
    }
}
