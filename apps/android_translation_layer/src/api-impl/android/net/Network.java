package android.net;

import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.UnknownHostException;
import javax.net.SocketFactory;

public class Network implements android.os.Parcelable {
	/* AOSP Network.netId (@hide) and the private DNS bypass flag. ATL has one network; it gets netId 100,
	 * the first id AOSP's NetIdManager hands out (MIN_NET_ID) */
	public final int netId;
	private final boolean mPrivateDnsBypass;
	private SocketFactory mSocketFactory;

	/** @hide ATL's one network */
	public Network() {
		this(100);
	}

	/** @hide */
	public Network(int netId) {
		this(netId, false);
	}

	/** @hide */
	public Network(int netId, boolean privateDnsBypass) {
		this.netId = netId;
		this.mPrivateDnsBypass = privateDnsBypass;
	}

	/** @hide */
	public Network(Network that) {
		this(that.netId, that.mPrivateDnsBypass);
	}

	/* AOSP describeContents()/writeToParcel()/CREATOR: netId and the bypass flag (Android 16 writes it) */
	public int describeContents() {
		return 0;
	}

	public void writeToParcel(android.os.Parcel dest, int flags) {
		dest.writeInt(netId);
		dest.writeBoolean(mPrivateDnsBypass);
	}

	public static final android.os.Parcelable.Creator<Network> CREATOR = new android.os.Parcelable.Creator<Network>() {
		public Network createFromParcel(android.os.Parcel in) {
			final int netId = in.readInt();
			final boolean bypass = in.readBoolean();
			return new Network(netId, bypass);
		}

		public Network[] newArray(int size) {
			return new Network[size];
		}
	};

	/* AOSP equals()/hashCode()/toString(): by netId */
	@Override
	public boolean equals(Object obj) {
		if (!(obj instanceof Network))
			return false;
		return this.netId == ((Network)obj).netId;
	}

	@Override
	public int hashCode() {
		return netId;
	}

	@Override
	public String toString() {
		return Integer.toString(netId);
	}

	/* AOSP Network.java: the NDK handle is the netId for the resolver above the magic value that
	 * libandroid's net.c checks */
	private static final long HANDLE_MAGIC = 0xcafed00dL;
	private static final int HANDLE_MAGIC_SIZE = 32;
	private static final int USE_LOCAL_NAMESERVERS_FLAG = 0x80000000;

	/** @hide */
	public int getNetIdForResolv() {
		return mPrivateDnsBypass ? (USE_LOCAL_NAMESERVERS_FLAG | netId) : netId;
	}

	public long getNetworkHandle() {
		if (netId == 0) {
			return 0L;
		}
		return (((long)getNetIdForResolv()) << HANDLE_MAGIC_SIZE) | HANDLE_MAGIC;
	}

	public static Network fromNetworkHandle(long networkHandle) {
		if (networkHandle == 0) {
			throw new IllegalArgumentException("Network.fromNetworkHandle refusing to instantiate NETID_UNSET Network.");
		}
		if ((networkHandle & ((1L << HANDLE_MAGIC_SIZE) - 1)) != HANDLE_MAGIC) {
			throw new IllegalArgumentException("Value passed to fromNetworkHandle() is not a network handle.");
		}
		final int netIdForResolv = (int)(networkHandle >>> HANDLE_MAGIC_SIZE);
		return new Network((netIdForResolv & ~USE_LOCAL_NAMESERVERS_FLAG),
		                   ((netIdForResolv & USE_LOCAL_NAMESERVERS_FLAG) != 0));
	}

	/* AOSP Network.java binds name lookups and sockets to this network's netId. ATL has one network
	 * (the host's), so each of them is the host's own resolver and socket factory */
	public java.net.InetAddress[] getAllByName(String host) throws java.net.UnknownHostException {
		if (!isHostNetwork()) throw new java.net.UnknownHostException(host);
		return java.net.InetAddress.getAllByName(host);
	}

	public java.net.InetAddress getByName(String host) throws java.net.UnknownHostException {
		if (!isHostNetwork()) throw new java.net.UnknownHostException(host);
		return java.net.InetAddress.getByName(host);
	}

	public synchronized SocketFactory getSocketFactory() {
		if (mSocketFactory == null) mSocketFactory = new BoundSocketFactory();
		return mSocketFactory;
	}

	private final class BoundSocketFactory extends SocketFactory {
		@Override public Socket createSocket() throws IOException {
			Socket socket = new Socket();
			try {
				bindSocket(socket);
				return socket;
			} catch (IOException | RuntimeException e) {
				try { socket.close(); } catch (IOException close) { e.addSuppressed(close); }
				throw e;
			}
		}
		private Socket connect(InetAddress host, int port, InetSocketAddress local) throws IOException {
			Socket socket = createSocket();
			try {
				if (local != null) socket.bind(local);
				socket.connect(new InetSocketAddress(host, port));
				return socket;
			} catch (IOException | RuntimeException e) {
				try { socket.close(); } catch (IOException close) { e.addSuppressed(close); }
				throw e;
			}
		}
		private Socket connect(String host, int port, InetSocketAddress local) throws IOException {
			IOException failure = null;
			for (InetAddress address : getAllByName(host)) {
				try {
					return connect(address, port, local);
				} catch (IOException e) {
					failure = e;
				}
			}
			throw failure != null ? failure : new UnknownHostException(host);
		}
		@Override public Socket createSocket(InetAddress host, int port) throws IOException {
			return connect(host, port, null);
		}
		@Override public Socket createSocket(String host, int port) throws IOException {
			return connect(host, port, null);
		}
		@Override public Socket createSocket(InetAddress host, int port, InetAddress local, int localPort) throws IOException {
			return connect(host, port, new InetSocketAddress(local, localPort));
		}
		@Override public Socket createSocket(String host, int port, InetAddress local, int localPort) throws IOException {
			return connect(host, port, new InetSocketAddress(local, localPort));
		}
	}

	/* The host URL handler applies the process ProxySelector and its per-host exclusions. */
	public java.net.URLConnection openConnection(java.net.URL url) throws java.io.IOException {
		checkHttp(url);
		return url.openConnection();
	}

	/* AOSP Network.openConnection(URL, Proxy): an HTTP or HTTPS connection whose names and sockets go through this
	 * network; on ATL's one network that is the platform's own URLConnection */
	public java.net.URLConnection openConnection(java.net.URL url, java.net.Proxy proxy) throws java.io.IOException {
		if (proxy == null)
			throw new IllegalArgumentException("proxy is null");
		checkHttp(url);
		return url.openConnection(proxy);
	}

	boolean isHostNetwork() {
		return netId == 100;
	}

	private void checkHttp(java.net.URL url) throws java.io.IOException {
		if (!isHostNetwork()) throw new java.net.NoRouteToHostException(toString());
		if (!"http".equals(url.getProtocol()) && !"https".equals(url.getProtocol()))
			throw new java.net.MalformedURLException(url.getProtocol());
	}

	// A socket on ATL already uses the host's sole network. Validate it
	// without taking ownership of the application's descriptor.
	public void bindSocket(java.net.Socket socket) throws java.io.IOException {
		socket.getReuseAddress();
		bindSocket(socket.getFileDescriptor$());
	}

	public void bindSocket(java.net.DatagramSocket socket) throws java.io.IOException {
		socket.getReuseAddress();
		bindSocket(socket.getFileDescriptor$());
	}

	public void bindSocket(java.io.FileDescriptor fd) throws java.io.IOException {
		if (!java.util.Objects.requireNonNull(fd).valid())
			throw new java.net.SocketException("Invalid descriptor");
		try {
			if (!(android.system.Os.getsockname(fd) instanceof java.net.InetSocketAddress))
				throw new java.net.SocketException("Only AF_INET/AF_INET6 sockets supported");
			java.net.SocketAddress peer = android.system.Os.getpeername(fd);
			if (!(peer instanceof java.net.InetSocketAddress)
			    || !((java.net.InetSocketAddress)peer).getAddress().isAnyLocalAddress())
				throw new java.net.SocketException("Socket is connected");
		} catch (android.system.ErrnoException e) {
			if (e.errno != android.system.OsConstants.ENOTCONN)
				throw e.rethrowAsSocketException();
		}
		if (!isHostNetwork() && netId != 0)
			throw new java.net.NoRouteToHostException(toString());
	}
}
