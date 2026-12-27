package android.net;

public class NetworkInfo implements android.os.Parcelable {
	public enum State {
		CONNECTED,
		CONNECTING,
		DISCONNECTED,
		DISCONNECTING,
		SUSPENDED,
		UNKNOWN
	}

	/* AOSP NetworkInfo.DetailedState (packages/modules/Connectivity, android16-release) */
	public enum DetailedState {
		IDLE,
		SCANNING,
		CONNECTING,
		AUTHENTICATING,
		OBTAINING_IPADDR,
		CONNECTED,
		SUSPENDED,
		DISCONNECTING,
		DISCONNECTED,
		FAILED,
		BLOCKED,
		VERIFYING_POOR_LINK,
		CAPTIVE_PORTAL_CHECK
	}

	private final int type;
	private int subtype;
	private final String typeName;
	private String subtypeName;
	private State state = State.UNKNOWN;
	private DetailedState detail = DetailedState.IDLE;
	private String reason, extraInfo;
	private boolean available, failover, roaming;

	public NetworkInfo(int type, int subtype, String typeName, String subtypeName) {
		if (!ConnectivityManager.isNetworkTypeValid(type))
			throw new IllegalArgumentException("Invalid network type " + type);
		this.type = type;
		this.subtype = subtype;
		this.typeName = typeName;
		this.subtypeName = subtypeName;
	}

	// The host link retains its transport identity when it goes down.
	public NetworkInfo(boolean available) {
		this(ConnectivityManager.TYPE_WIFI, 0, "WIFI", "UNKNOWN");
		this.available = available;
		setDetailedState(available ? DetailedState.CONNECTED : DetailedState.DISCONNECTED, null, null);
	}

	public NetworkInfo(NetworkInfo source) {
		synchronized (source) {
			type = source.type;
			subtype = source.subtype;
			typeName = source.typeName;
			subtypeName = source.subtypeName;
			state = source.state;
			detail = source.detail;
			reason = source.reason;
			extraInfo = source.extraInfo;
			available = source.available;
			failover = source.failover;
			roaming = source.roaming;
		}
	}

	public int getType() { return type; }
	public String getTypeName() { return typeName; }
	public synchronized int getSubtype() { return subtype; }
	public synchronized String getSubtypeName() { return subtypeName; }
	public synchronized State getState() { return state; }
	public synchronized DetailedState getDetailedState() { return detail; }
	public synchronized boolean isConnected() { return state == State.CONNECTED; }
	public synchronized boolean isConnectedOrConnecting() {
		return state == State.CONNECTED || state == State.CONNECTING;
	}
	public synchronized boolean isAvailable() { return available; }
	public synchronized boolean isFailover() { return failover; }
	public synchronized boolean isRoaming() { return roaming; }
	public synchronized String getReason() { return reason; }
	public synchronized String getExtraInfo() { return extraInfo; }

	/** @hide */
	public synchronized void setSubtype(int value, String name) { subtype = value; subtypeName = name; }
	/** @hide */
	public synchronized void setIsAvailable(boolean value) { available = value; }
	/** @hide */
	public synchronized void setFailover(boolean value) { failover = value; }
	/** @hide */
	public synchronized void setRoaming(boolean value) { roaming = value; }
	/** @hide */
	public synchronized void setExtraInfo(String value) { extraInfo = value; }

	public synchronized void setDetailedState(DetailedState next, String reason, String extraInfo) {
		switch (next) {
			case CONNECTING:
			case AUTHENTICATING:
			case OBTAINING_IPADDR:
			case VERIFYING_POOR_LINK:
			case CAPTIVE_PORTAL_CHECK:
				state = State.CONNECTING;
				break;
			case CONNECTED: state = State.CONNECTED; break;
			case DISCONNECTING: state = State.DISCONNECTING; break;
			case SUSPENDED: state = State.SUSPENDED; break;
			default: state = State.DISCONNECTED;
		}
		detail = next;
		this.reason = reason;
		this.extraInfo = extraInfo;
	}

	public int describeContents() { return 0; }

	public synchronized void writeToParcel(android.os.Parcel dest, int flags) {
		dest.writeInt(type);
		dest.writeInt(subtype);
		dest.writeString(typeName);
		dest.writeString(subtypeName);
		dest.writeString(state.name());
		dest.writeString(detail.name());
		dest.writeBoolean(failover);
		dest.writeBoolean(available);
		dest.writeBoolean(roaming);
		dest.writeString(reason);
		dest.writeString(extraInfo);
	}

	public static final Creator<NetworkInfo> CREATOR = new Creator<NetworkInfo>() {
		public NetworkInfo createFromParcel(android.os.Parcel in) {
			NetworkInfo info = new NetworkInfo(in.readInt(), in.readInt(), in.readString(), in.readString());
			info.state = State.valueOf(in.readString());
			info.detail = DetailedState.valueOf(in.readString());
			info.failover = in.readBoolean();
			info.available = in.readBoolean();
			info.roaming = in.readBoolean();
			info.reason = in.readString();
			info.extraInfo = in.readString();
			return info;
		}

		public NetworkInfo[] newArray(int size) { return new NetworkInfo[size]; }
	};
}
