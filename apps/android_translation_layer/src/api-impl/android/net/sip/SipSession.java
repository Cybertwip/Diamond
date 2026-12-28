package android.net.sip;

/* ATL does not advertise a SIP service. A pending operation on a detached
 * session must fail locally, never report successful registration or dialing. */
@Deprecated
public final class SipSession {
	public static class State {
		public static final int READY_TO_CALL = 0;
		public static final int REGISTERING = 1;
		public static final int DEREGISTERING = 2;
		public static final int INCOMING_CALL = 3;
		public static final int INCOMING_CALL_ANSWERING = 4;
		public static final int OUTGOING_CALL = 5;
		public static final int OUTGOING_CALL_RING_BACK = 6;
		public static final int OUTGOING_CALL_CANCELING = 7;
		public static final int IN_CALL = 8;
		public static final int PINGING = 9;
		/** @hide */
		public static final int ENDING_CALL = 10;
		public static final int NOT_DEFINED = 101;

		public static String toString(int state) {
			switch (state) {
				case READY_TO_CALL: return "READY_TO_CALL";
				case REGISTERING: return "REGISTERING";
				case DEREGISTERING: return "DEREGISTERING";
				case INCOMING_CALL: return "INCOMING_CALL";
				case INCOMING_CALL_ANSWERING: return "INCOMING_CALL_ANSWERING";
				case OUTGOING_CALL: return "OUTGOING_CALL";
				case OUTGOING_CALL_RING_BACK: return "OUTGOING_CALL_RING_BACK";
				case OUTGOING_CALL_CANCELING: return "OUTGOING_CALL_CANCELING";
				case IN_CALL: return "IN_CALL";
				case PINGING: return "PINGING";
				case ENDING_CALL: return "ENDING_CALL";
				default: return "NOT_DEFINED";
			}
		}

		private State() {
		}
	}

	public static class Listener {
		public void onCalling(SipSession session) {
		}

		public void onRinging(SipSession session, SipProfile caller, String sessionDescription) {
		}

		public void onRingingBack(SipSession session) {
		}

		public void onCallEstablished(SipSession session, String sessionDescription) {
		}

		public void onCallEnded(SipSession session) {
		}

		public void onCallBusy(SipSession session) {
		}

		public void onCallChangeFailed(SipSession session, int errorCode, String errorMessage) {
		}

		public void onError(SipSession session, int errorCode, String errorMessage) {
		}

		public void onRegistering(SipSession session) {
		}

		public void onRegistrationDone(SipSession session, int duration) {
		}

		public void onRegistrationFailed(SipSession session, int errorCode, String errorMessage) {
		}

		public void onRegistrationTimeout(SipSession session) {
		}
	
}

	private final SipProfile mLocalProfile;
	private volatile Listener mListener;
	private static final String UNAVAILABLE = "SIP service is not available";

	SipSession(SipProfile localProfile, Listener listener) {
		mLocalProfile = localProfile;
		mListener = listener;
	}

	public String getLocalIp() {
		return "127.0.0.1";
	}

	public SipProfile getLocalProfile() {
		return mLocalProfile;
	}

	public SipProfile getPeerProfile() {
		return null;
	}

	public int getState() {
		return State.NOT_DEFINED;
	}

	public boolean isInCall() {
		return getState() == State.IN_CALL;
	}

	public String getCallId() {
		return null;
	}

	public void setListener(Listener listener) {
		mListener = listener;
	}

	public void register(int duration) {
		Listener listener = mListener;
		if (listener != null)
			listener.onRegistrationFailed(this, SipErrorCode.CLIENT_ERROR, UNAVAILABLE);
	}

	public void unregister() {
		register(0);
	}

	private void callFailed() {
		Listener listener = mListener;
		if (listener != null)
			listener.onError(this, SipErrorCode.CLIENT_ERROR, UNAVAILABLE);
	}

	public void makeCall(SipProfile callee, String sessionDescription, int timeout) {
		callFailed();
	}

	public void answerCall(String sessionDescription, int timeout) {
		callFailed();
	}

	public void endCall() {
		callFailed();
	}

	public void changeCall(String sessionDescription, int timeout) {
		Listener listener = mListener;
		if (listener != null)
			listener.onCallChangeFailed(this, SipErrorCode.CLIENT_ERROR, UNAVAILABLE);
	}
}
