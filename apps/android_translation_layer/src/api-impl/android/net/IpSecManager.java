// SPDX-License-Identifier: GPL-3.0-only
package android.net;

import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.util.AndroidException;
import java.io.FileDescriptor;
import java.io.IOException;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.util.Objects;

/** The host can supply UDP encapsulation sockets. It has no Android IPsec
 * service to reserve SPIs or install kernel policies on behalf of APKs. */
public class IpSecManager {
	public static final int DIRECTION_IN = 0;
	public static final int DIRECTION_OUT = 1;

	public static final class ResourceUnavailableException extends AndroidException {
		ResourceUnavailableException(String message) { super(message); }
	}

	public static final class SpiUnavailableException extends AndroidException {
		private final int spi;

		SpiUnavailableException(String message, int spi) {
			super(message + " (spi: " + spi + ")");
			this.spi = spi;
		}

		public int getSpi() { return spi; }
	}

	public static final class SecurityParameterIndex implements AutoCloseable {
		private final int spi;
		private volatile boolean closed;

		private SecurityParameterIndex(int spi) { this.spi = spi; }
		public int getSpi() { return spi; }
		@Override public void close() { closed = true; }

		void checkOpen() {
			if (closed) throw new IllegalArgumentException("Invalid SecurityParameterIndex");
		}
	}

	public SecurityParameterIndex allocateSecurityParameterIndex(InetAddress destinationAddress)
			throws ResourceUnavailableException {
		Objects.requireNonNull(destinationAddress);
		if (destinationAddress.isAnyLocalAddress()) throw new IllegalArgumentException();
		throw new ResourceUnavailableException("No SPIs available");
	}

	public SecurityParameterIndex allocateSecurityParameterIndex(InetAddress destinationAddress, int requestedSpi)
			throws ResourceUnavailableException, SpiUnavailableException {
		if (Integer.compareUnsigned(requestedSpi, 256) < 0)
			throw new IllegalArgumentException(Integer.toString(requestedSpi));
		return allocateSecurityParameterIndex(destinationAddress);
	}

	public void applyTransportModeTransform(Socket socket, int direction, IpSecTransform transform) throws IOException {
		socket.getReuseAddress();
		applyTransportModeTransform(socket.getFileDescriptor$(), direction, transform);
	}

	public void applyTransportModeTransform(DatagramSocket socket, int direction, IpSecTransform transform) throws IOException {
		socket.getReuseAddress();
		applyTransportModeTransform(socket.getFileDescriptor$(), direction, transform);
	}

	public void applyTransportModeTransform(FileDescriptor socket, int direction, IpSecTransform transform) throws IOException {
		if (direction != DIRECTION_IN && direction != DIRECTION_OUT)
			throw new IllegalArgumentException(Integer.toString(direction));
		Objects.requireNonNull(transform).checkOpen();
		if (!Objects.requireNonNull(socket).valid()) throw new IOException("Invalid descriptor");
		// Never report an unprotected socket as protected.
		throw new IOException("IpSecService");
	}

	public void removeTransportModeTransforms(Socket socket) throws IOException {
		socket.getReuseAddress();
		removeTransportModeTransforms(socket.getFileDescriptor$());
	}

	public void removeTransportModeTransforms(DatagramSocket socket) throws IOException {
		socket.getReuseAddress();
		removeTransportModeTransforms(socket.getFileDescriptor$());
	}

	public void removeTransportModeTransforms(FileDescriptor socket) throws IOException {
		// This process cannot install a transform. Removal is idempotent for a valid socket.
		try {
			Os.getsockname(Objects.requireNonNull(socket));
		} catch (ErrnoException e) {
			throw e.rethrowAsIOException();
		}
	}

	public static final class UdpEncapsulationSocket implements AutoCloseable {
		private FileDescriptor descriptor;
		private final int port;

		private UdpEncapsulationSocket(int requestedPort) throws IOException, ResourceUnavailableException {
			FileDescriptor fd = null;
			try {
				fd = Os.socket(OsConstants.AF_INET, OsConstants.SOCK_DGRAM, OsConstants.IPPROTO_UDP);
				Os.fcntlInt(fd, OsConstants.F_SETFD, OsConstants.FD_CLOEXEC);
				Os.setsockoptInt(fd, OsConstants.IPPROTO_UDP, OsConstants.UDP_ENCAP, OsConstants.UDP_ENCAP_ESPINUDP);
				Os.bind(fd, InetAddress.getByAddress(new byte[4]), requestedPort);
				port = ((InetSocketAddress)Os.getsockname(fd)).getPort();
				descriptor = fd;
				fd = null;
			} catch (ErrnoException e) {
				if (e.errno == OsConstants.EMFILE || e.errno == OsConstants.ENFILE
				    || e.errno == OsConstants.ENOPROTOOPT || e.errno == OsConstants.EOPNOTSUPP)
					throw new ResourceUnavailableException(e.getMessage());
				throw e.rethrowAsIOException();
			} finally {
				if (fd != null) libcore.io.IoUtils.closeQuietly(fd);
			}
		}

		public synchronized FileDescriptor getFileDescriptor() { return descriptor; }
		public int getPort() { return port; }

		@Override public synchronized void close() throws IOException {
			FileDescriptor fd = descriptor;
			descriptor = null;
			if (fd != null) libcore.io.IoUtils.close(fd);
		}
	}

	public UdpEncapsulationSocket openUdpEncapsulationSocket(int port) throws IOException, ResourceUnavailableException {
		if (port < 1024 || port > 65535) throw new IllegalArgumentException(Integer.toString(port));
		return new UdpEncapsulationSocket(port);
	}

	public UdpEncapsulationSocket openUdpEncapsulationSocket() throws IOException, ResourceUnavailableException {
		return new UdpEncapsulationSocket(0);
	}
}
