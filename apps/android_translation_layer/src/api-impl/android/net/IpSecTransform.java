// SPDX-License-Identifier: GPL-3.0-only
package android.net;

import android.content.Context;
import android.os.OutcomeReceiver;
import java.io.IOException;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.util.Objects;
import java.util.concurrent.Executor;

public final class IpSecTransform implements AutoCloseable {
	private volatile boolean closed;

	private IpSecTransform() {}

	@Override public void close() { closed = true; }

	void checkOpen() {
		if (closed) throw new IllegalStateException("IpSecTransform");
	}

	public void requestIpSecTransformState(Executor executor, OutcomeReceiver<IpSecTransformState, RuntimeException> receiver) {
		Objects.requireNonNull(receiver);
		checkOpen();
		Objects.requireNonNull(executor).execute(() -> receiver.onError(new UnsupportedOperationException("IpSecService")));
	}

	public static class Builder {
		private IpSecAlgorithm encryption, authentication, authenticatedEncryption;
		private IpSecManager.UdpEncapsulationSocket localSocket;
		private int remotePort;

		public Builder(Context context) {
			Objects.requireNonNull(context);
		}

		public Builder setEncryption(IpSecAlgorithm algorithm) {
			encryption = Objects.requireNonNull(algorithm);
			return this;
		}

		public Builder setAuthentication(IpSecAlgorithm algorithm) {
			authentication = Objects.requireNonNull(algorithm);
			return this;
		}

		public Builder setAuthenticatedEncryption(IpSecAlgorithm algorithm) {
			authenticatedEncryption = Objects.requireNonNull(algorithm);
			return this;
		}

		public Builder setIpv4Encapsulation(IpSecManager.UdpEncapsulationSocket socket, int remotePort) {
			if (Objects.requireNonNull(socket).getFileDescriptor() == null)
				throw new IllegalArgumentException("Invalid UdpEncapsulationSocket");
			localSocket = socket;
			this.remotePort = remotePort;
			return this;
		}

		public IpSecTransform buildTransportModeTransform(InetAddress source, IpSecManager.SecurityParameterIndex spi)
				throws IOException, IpSecManager.ResourceUnavailableException, IpSecManager.SpiUnavailableException {
			Objects.requireNonNull(source);
			Objects.requireNonNull(spi).checkOpen();
			if (source.isAnyLocalAddress()) throw new IllegalArgumentException();
			if (localSocket != null && (!(source instanceof Inet4Address) || localSocket.getFileDescriptor() == null
			    || remotePort < 1 || remotePort > 65535)) throw new IllegalArgumentException();
			if (authenticatedEncryption != null) {
				if (authentication != null || encryption != null || !authenticatedEncryption.isAead())
					throw new IllegalArgumentException();
			} else if ((authentication == null && encryption == null)
			    || (authentication != null && !authentication.isAuthentication())
			    || (encryption != null && !encryption.isEncryption())) {
				throw new IllegalArgumentException();
			}
			throw new IpSecManager.ResourceUnavailableException("IpSecService");
		}
	}
}
