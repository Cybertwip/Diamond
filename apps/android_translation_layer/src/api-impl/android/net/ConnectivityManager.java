package android.net;

import android.app.PendingIntent;
import android.atl.annotation.Export;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Handler;
import android.os.HandlerThread;
import java.util.ArrayList;

public class ConnectivityManager {
	public static final String CONNECTIVITY_ACTION = "android.net.conn.CONNECTIVITY_CHANGE";
	public static final String EXTRA_NO_CONNECTIVITY = "noConnectivity";
	public static final String EXTRA_REASON = "reason";
	public static final String EXTRA_IS_FAILOVER = "isFailover";
	public static final String EXTRA_NETWORK_INFO = "networkInfo";
	public static final String EXTRA_EXTRA_INFO = "extraInfo";
	public static final String EXTRA_NETWORK_TYPE = "networkType";
	public static final int TYPE_MOBILE = 0;
	public static final int TYPE_WIFI = 1;
	public static final int TYPE_ETHERNET = 9;
	public static final int TYPE_VPN = 17;
	/* AOSP ConnectivityManager: the remaining deprecated network types, TYPE_NONE and TYPE_TEST (hidden) */
	public static final int TYPE_BLUETOOTH = 7;
	public static final int TYPE_DUMMY = 8;
	public static final int TYPE_MOBILE_DUN = 4;
	public static final int TYPE_MOBILE_HIPRI = 5;
	public static final int TYPE_MOBILE_MMS = 2;
	public static final int TYPE_MOBILE_SUPL = 3;
	public static final int TYPE_WIMAX = 6;
	private static final int TYPE_NONE = -1;
	private static final int TYPE_TEST = 18;
	private static final int MAX_NETWORK_TYPE = TYPE_TEST;
	private static final int MIN_NETWORK_TYPE = TYPE_MOBILE;

	/* AOSP ConnectivityManager: the MULTIPATH_PREFERENCE_* bits of getMultipathPreference() */
	public static final int MULTIPATH_PREFERENCE_HANDOVER = 1 << 0;
	public static final int MULTIPATH_PREFERENCE_RELIABILITY = 1 << 1;
	public static final int MULTIPATH_PREFERENCE_PERFORMANCE = 1 << 2;
	static final int MULTIPATH_PREFERENCE_UNMETERED = MULTIPATH_PREFERENCE_HANDOVER | MULTIPATH_PREFERENCE_RELIABILITY | MULTIPATH_PREFERENCE_PERFORMANCE;

	/* AOSP ConnectivityService.sendGeneralBroadcast(): the sticky CONNECTIVITY_ACTION of the default network.
	 * Built on the app's main thread at registerReceiver() time, so it reads the last known state without
	 * waiting for the initial async network probe; a later network-changed re-sends the sticky (onNetworkChanged). */
	static Intent connectivityIntent() {
		return connectivityIntent(nativeGetNetworkAvailableCached());
	}

	private static Intent connectivityIntent(boolean available) {
		Intent intent = new Intent(CONNECTIVITY_ACTION);
		intent.putExtra(EXTRA_NETWORK_TYPE, TYPE_WIFI);
		intent.putExtra(EXTRA_NO_CONNECTIVITY, !available);
		intent.putExtra(EXTRA_IS_FAILOVER, false);
		intent.putExtra(EXTRA_NETWORK_INFO, new NetworkInfo(available));
		return intent;
	}

	/* AOSP: a receiver registered for CONNECTIVITY_ACTION gets the sticky broadcast at once */
	public static Intent stickyIntentFor(IntentFilter filter) {
		return filter != null && filter.matchAction(CONNECTIVITY_ACTION) ? connectivityIntent() : null;
	}

	// static like in AOSP: apps call the no-argument constructor of their subclasses
	public static class NetworkCallback {
		/* AOSP: FLAG_NONE (hidden) and FLAG_INCLUDE_LOCATION_INFO; ATL's network has no location info to redact */
		public static final int FLAG_NONE = 0;
		public static final int FLAG_INCLUDE_LOCATION_INFO = 1 << 0;

		public NetworkCallback() {
			this(FLAG_NONE);
		}

		public NetworkCallback(int flags) {
			if ((flags & ~FLAG_INCLUDE_LOCATION_INFO) != 0)
				throw new IllegalArgumentException("Unknown network callback flags " + flags);
		}

		public void onAvailable(Network network) {}

		public void onLosing(Network network, int maxMsToLive) {}

		public void onLost(Network network) {}

		public void onUnavailable() {}

		public void onCapabilitiesChanged(Network network, NetworkCapabilities networkCapabilities) {}

		public void onLinkPropertiesChanged(Network network, LinkProperties linkProperties) {}

		public void onBlockedStatusChanged(Network network, boolean blocked) {}

		/* AOSP: called for a reservation (reserveNetwork) that was made */
		public void onReserved(NetworkCapabilities networkCapabilities) {}
	}

	/* AOSP ConnectivityManager.OnNetworkActiveListener */
	public interface OnNetworkActiveListener {
		void onNetworkActive();
	}

	/* the one network GNetworkMonitor reports on */
	private static final Network NETWORK = new Network();

	private static class Registration {
		final NetworkRequest request;
		final NetworkCallback callback;
		final PendingIntent operation;
		final Handler handler;
		volatile boolean cancelled;
		boolean reported;
		boolean everReported; // for the timeout of requestNetwork(..., int)

		Registration(NetworkRequest request, NetworkCallback callback, PendingIntent operation, Handler handler) {
			this.request = request == null ? null : new NetworkRequest.Builder(request).build();
			this.callback = callback;
			this.operation = operation;
			this.handler = handler;
		}
	}

	private static Handler connectivityThreadHandler;
	private static final Tracker tracker = new Tracker(new Host());

	/* AOSP ConnectivityManager.getRestrictBackgroundStatus() (API 24): the user's Data Saver; a desktop has none */
	public static final int RESTRICT_BACKGROUND_STATUS_DISABLED = 1;
	public static final int RESTRICT_BACKGROUND_STATUS_WHITELISTED = 2;
	public static final int RESTRICT_BACKGROUND_STATUS_ENABLED = 3;

	public int getRestrictBackgroundStatus() {
		return RESTRICT_BACKGROUND_STATUS_DISABLED;
	}

	public NetworkInfo getNetworkInfo(int networkType) {
		return networkType == TYPE_WIFI ? new NetworkInfo(nativeGetNetworkAvailable()) : null;
	}

	public NetworkInfo getNetworkInfo(Network network) {
		// like AOSP: no network, no info
		return NETWORK.equals(network) ? getActiveNetworkInfo() : null;
	}

	public NetworkInfo getActiveNetworkInfo() {
		// like AOSP: null without a default network
		return nativeGetNetworkAvailable() ? new NetworkInfo(true) : null;
	}

	public native boolean isActiveNetworkMetered();

	protected static native boolean nativeGetNetworkAvailable();

	/* like nativeGetNetworkAvailable() but never waits for the initial async network probe: the sticky built
	 * on the main thread at registration must not block (microG's one-shot isConnected() keeps the blocking one) */
	protected static native boolean nativeGetNetworkAvailableCached();

	/* starts watching GNetworkMonitor; changes arrive in onNetworkChanged() */
	private static native void nativeStartMonitoring();

	public NetworkInfo[] getAllNetworkInfo() {
		NetworkInfo info = getActiveNetworkInfo();
		return info != null ? new NetworkInfo[] {info} : new NetworkInfo[0];
	}

	public Network getActiveNetwork() {
		return nativeGetNetworkAvailable() ? NETWORK : null;
	}

	public Network[] getAllNetworks() {
		Network network = getActiveNetwork();
		return network != null ? new Network[] {network} : new Network[0];
	}

	public NetworkCapabilities getNetworkCapabilities(Network network) {
		// as in getActiveNetworkInfo, a null network means there is none to report on
		return NETWORK.equals(network) && nativeGetNetworkAvailable() ? wifiCapabilities(isActiveNetworkMetered()) : null;
	}

	static NetworkCapabilities wifiCapabilities(boolean metered) {
		NetworkCapabilities capabilities = new NetworkCapabilities();
		capabilities.addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET);
		capabilities.addCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED);

		capabilities.addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_SUSPENDED);
		capabilities.addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_ROAMING);
		if (!metered)
			capabilities.addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED);

		capabilities.addTransportType(NetworkCapabilities.TRANSPORT_WIFI);

		return capabilities;
	}

	public void registerNetworkCallback(NetworkRequest request, NetworkCallback callback) {
		register(request, callback, null, null);
	}

	public void registerNetworkCallback(NetworkRequest request, NetworkCallback callback, Handler handler) {
		register(request, callback, null, handler);
	}

	/* AOSP: a listen request (LISTEN_FOR_BEST) on the request's capabilities; ATL has one network, so it behaves
	 * like registerNetworkCallback() */
	public void registerBestMatchingNetworkCallback(NetworkRequest request, NetworkCallback callback, Handler handler) {
		register(request, callback, null, handler);
	}

	public void registerNetworkCallback(NetworkRequest request, PendingIntent operation) {
		register(request, null, operation, null);
	}

	/* AOSP ConnectivityManager.requestNetwork(): the callback follows the network that satisfies the
	 * request; ATL has only the host's network, so it is the network the request matches */
	public void requestNetwork(NetworkRequest request, NetworkCallback callback) {
		register(request, callback, null, null);
	}

	public void requestNetwork(NetworkRequest request, NetworkCallback callback, Handler handler) {
		register(request, callback, null, handler);
	}

	/* AOSP requestNetwork(NetworkRequest, PendingIntent): the intent is sent when a matching network is up */
	public void requestNetwork(NetworkRequest request, PendingIntent operation) {
		if (operation == null)
			throw new NullPointerException("PendingIntent cannot be null.");
		register(request, null, operation, null);
	}

	/* AOSP requestNetwork(NetworkRequest, NetworkCallback, int): checkTimeout(), then the request; when no matching
	 * network was found within the time, onUnavailable() follows and the request is released */
	public void requestNetwork(NetworkRequest request, NetworkCallback callback, int timeoutMs) {
		requestNetwork(request, callback, null, timeoutMs);
	}

	public void requestNetwork(NetworkRequest request, NetworkCallback callback, Handler handler, int timeoutMs) {
		if (timeoutMs <= 0) {
			throw new IllegalArgumentException("timeoutMs must be strictly positive.");
		}
		tracker.register(request, callback, null, handler, timeoutMs);
	}

	/* AOSP reserveNetwork() (RESERVATION request): only an Ethernet provider can reserve a network, and ATL has
	 * none, so the system decides that the reservation can never be fulfilled: onUnavailable() */
	public void reserveNetwork(NetworkRequest request, Handler handler, final NetworkCallback networkCallback) {
		if (request == null || networkCallback == null)
			throw new NullPointerException();
		(handler != null ? handler : getConnectivityThreadHandler()).post(new Runnable() {
			public void run() {
				networkCallback.onUnavailable();
			}
		});
	}

	public void registerDefaultNetworkCallback(NetworkCallback callback) {
		register(null, callback, null, null);
	}

	public void registerDefaultNetworkCallback(NetworkCallback callback, Handler handler) {
		register(null, callback, null, handler);
	}

	public void unregisterNetworkCallback(NetworkCallback callback) {
		if (callback == null) throw new NullPointerException("callback");
		tracker.unregister(callback, null);
	}

	public void unregisterNetworkCallback(PendingIntent operation) {
		if (operation == null) throw new NullPointerException("operation");
		tracker.unregister(null, operation);
	}

	private void register(NetworkRequest request, NetworkCallback callback, PendingIntent operation, Handler handler) {
		tracker.register(request, callback, operation, handler, 0);
	}

	static synchronized Handler getConnectivityThreadHandler() {
		if (connectivityThreadHandler == null) {
			HandlerThread thread = new HandlerThread("ConnectivityThread");
			thread.setDaemon(true);
			thread.start();
			connectivityThreadHandler = new Handler(thread.getLooper());
		}
		return connectivityThreadHandler;
	}

	// All probes, including the portal's first potentially blocking reply, run
	// outside both the registration lock and the app's callback handler.
	static class Host {
		boolean available() {
			nativeStartMonitoring();
			return nativeGetNetworkAvailable();
		}
		NetworkCapabilities capabilities() {
			return wifiCapabilities(new ConnectivityManager().isActiveNetworkMetered());
		}
		LinkProperties properties() { return LinkProperties.forHost(); }
		void broadcast(boolean available) {
			Context.sendBroadcastToReceivers(connectivityIntent(available));
		}
	}

	static final class Tracker {
		private final ArrayList<Registration> registrations = new ArrayList<>();
		private final Host host;
		// Accessed only on ConnectivityThread. A network update replaces both
		// snapshots. The mutable copies sent to applications never flow back.
		private boolean started;
		private Boolean broadcastState;
		private NetworkCapabilities current;
		private LinkProperties link;

		Tracker(Host host) { this.host = host; }

		void register(NetworkRequest request, NetworkCallback callback, PendingIntent operation, Handler handler, int timeout) {
			if (callback == null && operation == null)
				throw new IllegalArgumentException("null NetworkCallback");
			Handler worker = getConnectivityThreadHandler();
			Registration r = new Registration(request, callback, operation, handler != null ? handler : worker);
			synchronized (registrations) {
				registrations.add(r);
			}
			worker.post(() -> {
				if (r.cancelled) return;
				if (!started) {
					update(host.available(), false);
				} else {
					deliver(r, false, false);
				}
			});
			if (timeout > 0) {
				r.handler.postDelayed(() -> {
					synchronized (registrations) {
						if (r.everReported || !registrations.remove(r)) return;
						r.cancelled = true;
					}
					r.callback.onUnavailable();
				}, timeout);
			}
		}

		void unregister(NetworkCallback callback, PendingIntent operation) {
			synchronized (registrations) {
				for (int i = registrations.size() - 1; i >= 0; --i) {
					Registration r = registrations.get(i);
					if (callback != null ? callback == r.callback : operation.equals(r.operation)) {
						r.cancelled = true;
						registrations.remove(i);
					}
				}
			}
		}

		void changed(boolean available) {
			getConnectivityThreadHandler().post(() -> update(available, true));
		}

		private void update(boolean available, boolean event) {
			started = true;
			NetworkCapabilities next = available ? host.capabilities() : null;
			boolean capsChanged = !java.util.Objects.equals(current, next);
			current = next;
			Registration[] targets;
			synchronized (registrations) {
				targets = registrations.toArray(new Registration[registrations.size()]);
			}
			LinkProperties previous = link;
			link = null;
			if (available && previous != null && targets.length != 0) link = host.properties();
			boolean linkChanged = link != null && !link.equals(previous);
			for (Registration r : targets) deliver(r, capsChanged, linkChanged);
			// A monitor event can arrive while the initial query waits. The
			// query must not consume a transition owed to sticky receivers.
			if (event && (broadcastState == null || broadcastState != available)) {
				broadcastState = available;
				host.broadcast(available);
			}
		}

		private void deliver(Registration r, boolean capsChanged, boolean linkChanged) {
			if (r.cancelled) return;
			final NetworkCapabilities caps = current;
			boolean matches = caps != null && (r.request == null || r.request.canBeSatisfiedBy(caps));
			boolean first = !r.reported;
			if ((!matches && first) || (matches && !first && !capsChanged && !linkChanged)) return;
			synchronized (registrations) {
				if (r.cancelled) return;
				r.reported = matches;
				r.everReported |= matches;
			}
			if (r.operation != null) {
				if (matches && first) r.handler.post(() -> {
					if (r.cancelled) return;
					try {
						r.operation.send();
					} catch (PendingIntent.CanceledException e) {
						unregister(null, r.operation);
					}
				});
				return;
			}
			if (matches && link == null) link = host.properties();
			final LinkProperties properties = link;
			NetworkCallback cb = r.callback;
			r.handler.post(() -> {
				if (r.cancelled) return;
				if (!matches) {
					cb.onLost(NETWORK);
					return;
				}
				if (first) cb.onAvailable(NETWORK);
				if (!r.cancelled && (first || capsChanged))
					cb.onCapabilitiesChanged(NETWORK, new NetworkCapabilities(caps));
				if (!r.cancelled && (first || linkChanged))
					cb.onLinkPropertiesChanged(NETWORK, new LinkProperties(properties));
				if (!r.cancelled && first) cb.onBlockedStatusChanged(NETWORK, false);
			});
		}
	}

	@Export
	private static void onNetworkChanged(boolean available) {
		tracker.changed(available);
	}

	/* AOSP releaseNetworkRequest(PendingIntent): the same as unregisterNetworkCallback(PendingIntent), null refused */
	public void releaseNetworkRequest(PendingIntent operation) {
		if (operation == null)
			throw new NullPointerException("PendingIntent cannot be null.");
		unregisterNetworkCallback(operation);
	}

	public ProxyInfo getDefaultProxy() { return Proxy.getDefaultProxy(); }

	/* AOSP: the link of the given network; ATL has one, the computer's */
	public LinkProperties getLinkProperties(Network network) {
		return NETWORK.equals(network) && nativeGetNetworkAvailable() ? LinkProperties.forHost() : null;
	}

	/* AOSP: the network the process is bound to, null when none is; ATL has one network, so binding changes
	 * nothing but is remembered for getBoundNetworkForProcess() */
	private static volatile Network boundNetwork;

	public boolean bindProcessToNetwork(Network network) {
		return setProcessDefaultNetwork(network);
	}

	@Deprecated
	public static boolean setProcessDefaultNetwork(Network network) {
		if (network != null && !network.isHostNetwork()) return false;
		boundNetwork = network;
		return true;
	}

	public Network getBoundNetworkForProcess() {
		return getProcessDefaultNetwork();
	}

	@Deprecated
	public static Network getProcessDefaultNetwork() {
		return boundNetwork;
	}

	public void reportNetworkConnectivity(Network network, boolean hasConnectivity) {
		if (network != null && !NETWORK.equals(network)) return;
		if (!ConnectivityDiagnosticsManager.hasCallbacks()) return;
		getConnectivityThreadHandler().post(() -> ConnectivityDiagnosticsManager.report(
		    NETWORK, getNetworkCapabilities(NETWORK), hasConnectivity));
	}

	/* AOSP reportBadNetwork(): reportNetworkConnectivity(network, true) and then (network, false) */
	@Deprecated
	public void reportBadNetwork(Network network) {
		reportNetworkConnectivity(network, true);
		reportNetworkConnectivity(network, false);
	}

	/* AOSP: "assume that background data is allowed" */
	@Deprecated
	public boolean getBackgroundDataSetting() {
		return true;
	}

	@Deprecated
	public void setBackgroundDataSetting(boolean allowBackgroundData) {}

	/* Only an active VPN can inspect ownership. ATL has no VPN consent service. */
	public int getConnectionOwnerUid(int protocol, java.net.InetSocketAddress local, java.net.InetSocketAddress remote) {
		java.util.Objects.requireNonNull(local);
		java.util.Objects.requireNonNull(remote);
		if (protocol != android.system.OsConstants.IPPROTO_TCP && protocol != android.system.OsConstants.IPPROTO_UDP)
			throw new IllegalArgumentException(Integer.toString(protocol));
		throw new SecurityException(VpnService.SERVICE_INTERFACE);
	}

	/* AOSP ConnectivityManager: removed functionality, TYPE_NONE and a no-op setter */
	@Deprecated
	public void setNetworkPreference(int preference) {}

	@Deprecated
	public int getNetworkPreference() {
		return TYPE_NONE;
	}

	@Deprecated
	public static boolean isNetworkTypeValid(int networkType) {
		return MIN_NETWORK_TYPE <= networkType && networkType <= MAX_NETWORK_TYPE;
	}

	/* ConnectivityService.requestBandwidthUpdate(): true when the network is up (the service polls its
	 * bandwidth), false for a network that is no longer valid */
	public boolean requestBandwidthUpdate(Network network) {
		return NETWORK.equals(network) && nativeGetNetworkAvailable();
	}

	/* ConnectivityService.getMultipathPreference(): an unmetered network gets all bits; for a metered one
	 * NetworkPolicyManager has no preference and config_networkMeteredMultipathPreference is 0 */
	public int getMultipathPreference(Network network) {
		if (NETWORK.equals(network) && nativeGetNetworkAvailable() && !isActiveNetworkMetered())
			return MULTIPATH_PREFERENCE_UNMETERED;
		return 0;
	}

	/* ConnectivityService.getNetworkWatchlistConfigHash(): null, there is no network watchlist config */
	public byte[] getNetworkWatchlistConfigHash() {
		return null;
	}

	/* AOSP: the data network of a desktop is not a radio with a power state, so it is always active
	 * (NetworkActivityTracker.isDefaultNetworkActive()); the listeners are never called */
	private final java.util.ArrayList<OnNetworkActiveListener> networkActiveListeners = new java.util.ArrayList<>();

	public void addDefaultNetworkActiveListener(OnNetworkActiveListener l) {
		synchronized (networkActiveListeners) {
			networkActiveListeners.add(l);
		}
	}

	public void removeDefaultNetworkActiveListener(OnNetworkActiveListener l) {
		synchronized (networkActiveListeners) {
			if (!networkActiveListeners.remove(l))
				throw new IllegalArgumentException("Listener was not registered.");
		}
	}

	public boolean isDefaultNetworkActive() {
		return true;
	}

	public SocketKeepalive createSocketKeepalive(Network network, IpSecManager.UdpEncapsulationSocket socket,
			java.net.InetAddress source, java.net.InetAddress destination, java.util.concurrent.Executor executor,
			SocketKeepalive.Callback callback) {
		return new SocketKeepalive(network, socket, source, destination, executor, callback) {};
	}
}
