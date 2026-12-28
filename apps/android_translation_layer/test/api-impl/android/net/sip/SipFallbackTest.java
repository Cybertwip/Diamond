// SPDX-License-Identifier: GPL-3.0-only
package android.net.sip;

import junit.framework.TestCase;

public class SipFallbackTest extends TestCase {
	public void testDetachedSessionAndListenerDefaults() throws Exception {
		SipProfile profile = new SipProfile.Builder("sip:user@example.test").build();
		assertEquals(0, profile.describeContents());
		SipSession.Listener listener = new SipSession.Listener();
		SipSession session = new SipSession(profile, listener);
		assertSame(profile, session.getLocalProfile());
		assertEquals("127.0.0.1", session.getLocalIp());
		assertNull(session.getPeerProfile());
		assertNull(session.getCallId());
		assertEquals(SipSession.State.NOT_DEFINED, session.getState());
		listener.onCalling(session);
		listener.onRinging(session, profile, "");
		listener.onRingingBack(session);
		listener.onCallEstablished(session, "");
		listener.onCallBusy(session);
		listener.onCallChangeFailed(session, SipErrorCode.CLIENT_ERROR, "");
		listener.onError(session, SipErrorCode.CLIENT_ERROR, "");
		listener.onCallEnded(session);
		listener.onRegistering(session);
		listener.onRegistrationDone(session, 1);
		listener.onRegistrationFailed(session, SipErrorCode.CLIENT_ERROR, "");
		listener.onRegistrationTimeout(session);
		assertFalse(session.isInCall());
		assertEquals(SipSession.State.NOT_DEFINED, session.getState());

		int[] failure = new int[1];
		session.setListener(new SipSession.Listener() {
			@Override public void onRegistrationFailed(SipSession source, int code, String detail) {
				assertSame(session, source);
				failure[0] = code;
			}
		});
		session.register(60);
		assertEquals(SipErrorCode.CLIENT_ERROR, failure[0]);
	}

	public void testAudioErrorsDoNotTriggerOnChanged() {
		SipAudioCall.Listener base = new SipAudioCall.Listener();
		base.onChanged(null);
		int[] calls = new int[1];
		SipAudioCall.Listener listener = new SipAudioCall.Listener() {
			@Override public void onChanged(SipAudioCall call) { calls[0]++; }
		};
		listener.onCalling(null);
		listener.onError(null, SipErrorCode.CLIENT_ERROR, "");
		assertEquals(1, calls[0]);
	}
}
