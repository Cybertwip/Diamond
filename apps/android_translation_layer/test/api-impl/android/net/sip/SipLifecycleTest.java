// SPDX-License-Identifier: GPL-3.0-only
package android.net.sip;

import java.util.ArrayList;
import java.util.Arrays;
import junit.framework.TestCase;

@SuppressWarnings("deprecation")
public class SipLifecycleTest extends TestCase {
    public void testNoRtpGroupDoesNotPretendAudioStarted() throws Exception {
        SipProfile profile = new SipProfile.Builder("sip:caller@example.test").build();
        SipAudioCall call = new SipAudioCall(null, profile);
        ArrayList<Integer> errors = new ArrayList<>();
        call.setListener(new SipAudioCall.Listener() {
            @Override public void onReadyToCall(SipAudioCall source) { assertSame(call, source); errors.add(0); }
            @Override public void onError(SipAudioCall source, int code, String message) { errors.add(code); }
        }, true);
        call.startAudio();
        assertEquals(Arrays.asList(0, SipErrorCode.CLIENT_ERROR), errors);
        assertEquals(SipSession.State.READY_TO_CALL, call.getState());
        assertSame(profile, call.getLocalProfile());
        assertNull(call.getPeerProfile());
        assertFalse(call.isInCall());
        call.endCall();
        call.close();
    }

    public void testDetachedSessionReportsFailureAndStopsAfterListenerRemoval() {
        ArrayList<String> events = new ArrayList<>();
        SipSession session = new SipSession(null, new SipSession.Listener() {
            @Override public void onRegistrationFailed(SipSession s, int code, String message) {
                assertEquals(SipErrorCode.CLIENT_ERROR, code);
                events.add("registration");
            }
            @Override public void onCallChangeFailed(SipSession s, int code, String message) { events.add("change"); }
            @Override public void onError(SipSession s, int code, String message) { events.add("call"); }
        });
        session.register(30);
        session.unregister();
        session.answerCall("", 1);
        session.changeCall("", 1);
        session.setListener(null);
        session.endCall();
        assertFalse(session.isInCall());
        assertEquals(Arrays.asList("registration", "registration", "call", "change"), events);
    }
}
