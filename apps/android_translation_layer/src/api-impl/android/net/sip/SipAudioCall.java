package android.net.sip;

import android.content.Context;
import android.os.Message;

/* Legacy SipAudioCall. Android audio routing and completion callbacks work
 * independently of whether this device has a SIP transport. */
@Deprecated
public class SipAudioCall {
	public static class Listener {
		public void onCalling(SipAudioCall call) {
			onChanged(call);
		}

		public void onRinging(SipAudioCall call, SipProfile caller) {
			onChanged(call);
		}

		public void onRingingBack(SipAudioCall call) {
			onChanged(call);
		}

		public void onCallEstablished(SipAudioCall call) {
			onChanged(call);
		}

		public void onCallEnded(SipAudioCall call) {
			onChanged(call);
		}

		public void onCallBusy(SipAudioCall call) {
			onChanged(call);
		}

		public void onCallHeld(SipAudioCall call) {
			onChanged(call);
		}

		public void onError(SipAudioCall call, int errorCode, String errorMessage) {
		}

		public void onReadyToCall(SipAudioCall call) {
			onChanged(call);
		}

		public void onChanged(SipAudioCall call) {
		}
	
}

	private final SipProfile mLocalProfile;
	private final Context mContext;
	private volatile Listener mListener;
	private SipSession mSession;
	private boolean mMuted = false;
	private boolean mHold = false;

	public SipAudioCall(Context context, SipProfile localProfile) {
		mContext = context;
		mLocalProfile = localProfile;
	}

	public void setListener(Listener listener) {
		setListener(listener, false);
	}

	public void setListener(Listener listener, boolean callbackImmediately) {
		mListener = listener;
		if (listener == null || !callbackImmediately)
			return;
		switch (getState()) {
			case SipSession.State.READY_TO_CALL: listener.onReadyToCall(this); break;
			case SipSession.State.INCOMING_CALL: listener.onRinging(this, getPeerProfile()); break;
			case SipSession.State.OUTGOING_CALL: listener.onCalling(this); break;
			case SipSession.State.OUTGOING_CALL_RING_BACK: listener.onRingingBack(this); break;
			case SipSession.State.IN_CALL:
				if (isOnHold()) listener.onCallHeld(this);
				else listener.onCallEstablished(this);
				break;
		}
	}

	public SipProfile getLocalProfile() {
		return mLocalProfile;
	}

	public synchronized SipProfile getPeerProfile() {
		return mSession != null ? mSession.getPeerProfile() : null;
	}

	public synchronized int getState() {
		return mSession != null ? mSession.getState() : SipSession.State.READY_TO_CALL;
	}

	public synchronized boolean isInCall() {
		return mSession != null && mSession.isInCall();
	}

	public boolean isOnHold() {
		return mHold;
	}

	public synchronized void close() {
		if (mSession != null) mSession.setListener(null);
		mSession = null;
		mHold = false;
	}

	public synchronized void attachCall(SipSession session, String sessionDescription) throws SipException {
		if (mContext == null || !SipManager.isVoipSupported(mContext))
			throw new SipException("VOIP API is not supported");
		if (session == null) throw new SipException("Missing SIP session");
		close();
		mSession = session;
		session.setListener(new SipSession.Listener() {
			@Override public void onError(SipSession source, int code, String message) {
				Listener listener = mListener;
				try {
					if (listener != null) listener.onError(SipAudioCall.this, code, message);
				} finally {
					synchronized (SipAudioCall.this) {
						if (mSession == source) close();
					}
				}
			}
			@Override public void onCallEnded(SipSession source) {
				Listener listener = mListener;
				synchronized (SipAudioCall.this) {
					if (mSession != source) return;
					close();
				}
				if (listener != null) listener.onCallEnded(SipAudioCall.this);
			}
		});
	}

	public void makeCall(SipProfile peerProfile, SipSession sipSession, int timeout) throws SipException {
		throw new SipException("SIP service is not available");
	}

	public void endCall() throws SipException {
		SipSession session;
		synchronized (this) {
			session = mSession;
			mHold = false;
		}
		if (session != null) session.endCall();
	}

	public void holdCall(int timeout) throws SipException {
		throw new SipException("SIP service is not available");
	}

	public void answerCall(int timeout) throws SipException {
		throw new SipException("SIP service is not available");
	}

	public void continueCall(int timeout) throws SipException {
		throw new SipException("SIP service is not available");
	}

	public void toggleMute() {
		mMuted = !mMuted;
	}

	public boolean isMuted() {
		return mMuted;
	}

	public void setSpeakerMode(boolean speakerMode) {
		android.media.AudioManager audio = (android.media.AudioManager)mContext.getSystemService(Context.AUDIO_SERVICE);
		if (audio != null) audio.setSpeakerphoneOn(speakerMode);
	}

	public void sendDtmf(int code) {
		sendDtmf(code, null);
	}

	public void sendDtmf(int code, Message result) {
		// Android sends the completion even if there is no joined RTP group.
		if (result != null) result.sendToTarget();
	}

	public void startAudio() {
		Listener listener = mListener;
		try {
			if (listener != null)
				listener.onError(this, SipErrorCode.CLIENT_ERROR,
						getState() == SipSession.State.READY_TO_CALL ? "mPeerSd = null" : "RTP audio is unavailable");
		} finally {
			close();
		}
	}
}
