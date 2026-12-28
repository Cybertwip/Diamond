package android.media.tv;

import android.graphics.Rect;
import android.media.AudioPresentation;
import android.net.Uri;
import android.os.Bundle;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Objects;

public abstract class TvInputService extends android.app.Service {
    public TvInputService()  {}
    public final android.os.IBinder onBind(android.content.Intent intent) {
        return TvServiceConnection.endpoint(this);
    }
    public android.media.tv.TvInputService.RecordingSession onCreateRecordingSession(String arg0) { return null; }
    public android.media.tv.TvInputService.RecordingSession onCreateRecordingSession(String arg0, String arg1) { return onCreateRecordingSession(arg0); }
    public abstract android.media.tv.TvInputService.Session onCreateSession(String arg0);
    public android.media.tv.TvInputService.Session onCreateSession(String arg0, String arg1) { return onCreateSession(arg0); }
    public android.media.tv.TvInputService.Session onCreateSession(String arg0, String arg1, android.content.AttributionSource arg2) { return onCreateSession(arg0, arg1); }
    public static final int PRIORITY_HINT_USE_CASE_TYPE_BACKGROUND = 100; // 0x64;
    public static final int PRIORITY_HINT_USE_CASE_TYPE_LIVE = 400; // 0x190;
    public static final int PRIORITY_HINT_USE_CASE_TYPE_PLAYBACK = 300; // 0x12c;
    public static final int PRIORITY_HINT_USE_CASE_TYPE_RECORD = 500; // 0x1f4;
    public static final int PRIORITY_HINT_USE_CASE_TYPE_SCAN = 200; // 0xc8;
    public static final String SERVICE_INTERFACE = "android.media.tv.TvInputService";
    public static final String SERVICE_META_DATA = "android.media.tv.input";

    public abstract static class HardwareSession extends android.media.tv.TvInputService.Session {
        public HardwareSession(android.content.Context arg0)  { super(arg0);}
        public abstract String getHardwareInputId();
        public void onHardwareVideoAvailable() {  }
        public void onHardwareVideoUnavailable(int arg0) {  }
        public final boolean onSetSurface(android.view.Surface surface) {
            android.util.Log.e("TvInputService", "onSetSurface() should not be called in HardwareProxySession.");
            return false;
        }
    }

    public abstract static class RecordingSession {
        final TvServiceConnection.Events<TvRecordingClient> events = new TvServiceConnection.Events<>();

        public RecordingSession(android.content.Context context) {}
        public void notifyError(int error) {
            int valid = error >= TvInputManager.RECORDING_ERROR_UNKNOWN
                    && error <= TvInputManager.RECORDING_ERROR_RESOURCE_BUSY
                    ? error : TvInputManager.RECORDING_ERROR_UNKNOWN;
            events.post(client -> client.error(valid));
        }
        public void notifyRecordingStopped(Uri recordedProgramUri) {
            events.post(client -> client.stopped(recordedProgramUri));
        }
        public void notifyTuned(Uri channelUri) {
            events.post(client -> client.tuned(channelUri));
        }
        public void onAppPrivateCommand(String arg0, android.os.Bundle arg1) {  }
        public void onPauseRecording(android.os.Bundle arg0) {  }
        public abstract void onRelease();
        public void onResumeRecording(android.os.Bundle arg0) {  }
        public abstract void onStartRecording(android.net.Uri arg0);
        public void onStartRecording(android.net.Uri programUri, android.os.Bundle params) { onStartRecording(programUri); }
        public abstract void onStopRecording();
        public abstract void onTune(android.net.Uri arg0);
        public void onTune(android.net.Uri channelUri, android.os.Bundle params) { onTune(channelUri); }
    }

    public abstract static class Session implements android.view.KeyEvent.Callback {
        final TvServiceConnection.Events<TvView> events = new TvServiceConnection.Events<>();

        public Session(android.content.Context context) {}

        public void layoutSurface(int left, int top, int right, int bottom) {
            Rect frame = TvSurface.frame(left, top, right, bottom);
            events.post(view -> view.surface.setFrame(frame));
        }

        public void setOverlayViewEnabled(boolean enabled) {
            events.post(view -> view.surface.setEnabled(enabled));
        }

        public void notifyAdBufferConsumed(AdBuffer buffer) {
            events.postBuffer(buffer, (view, copy) ->
                    view.interactive(app -> app.onAdBufferConsumed(copy)));
        }

        public void notifyAdResponse(AdResponse response) {
            events.post(view -> view.interactive(app -> app.onAdResponse(response)));
        }

        public void notifyBroadcastInfoResponse(BroadcastInfoResponse response) {
            events.post(view -> view.interactive(app -> app.onBroadcastInfoResponse(response)));
        }

        public void sendTvInputSessionData(String type, Bundle data) {
            Bundle copy = new Bundle(data);
            events.post(view -> {
                if (view.links.ad != null) view.links.ad.onTvInputSessionData(type, copy);
            });
        }

        public void notifyAitInfoUpdated(AitInfo aitInfo) {
            events.post(view -> view.callback((cb, id) -> cb.onAitInfoUpdated(id, aitInfo)));
        }

        public void notifyAudioPresentationChanged(List<AudioPresentation> audioPresentations) {
            List<AudioPresentation> copy = new ArrayList<>(audioPresentations);
            events.post(view -> view.audioChanged(copy));
        }

        public void notifyAudioPresentationSelected(int presentationId, int programId) {
            events.post(view -> view.audioSelected(presentationId, programId));
        }

        public void notifyAvailableSpeeds(float[] speeds) {
            float[] copy = speeds.clone();
            Arrays.sort(copy);
            events.post(view -> view.callback((cb, id) -> cb.onAvailableSpeeds(id, copy)));
        }

        public void notifyChannelRetuned(Uri channelUri) {
            events.post(view -> view.callback((cb, id) -> cb.onChannelRetuned(id, channelUri)));
        }

        public void notifyContentAllowed() {
            events.post(view -> {
                view.callback(TvView.TvInputCallback::onContentAllowed);
                view.interactive(app -> app.onContentAllowed());
            });
        }

        public void notifyContentBlocked(TvContentRating rating) {
            Objects.requireNonNull(rating);
            events.post(view -> {
                view.callback((cb, id) -> cb.onContentBlocked(id, rating));
                view.interactive(app -> app.onContentBlocked(rating));
            });
        }

        public void notifyCueingMessageAvailability(boolean available) {
            events.post(view -> view.callback((cb, id) -> cb.onCueingMessageAvailability(id, available)));
        }

        public void notifySignalStrength(int strength) {
            events.post(view -> {
                view.callback((cb, id) -> cb.onSignalStrengthUpdated(id, strength));
                view.interactive(app -> app.onSignalStrength(strength));
            });
        }

        public void notifyTimeShiftMode(int mode) {
            events.post(view -> view.callback((cb, id) -> cb.onTimeShiftMode(id, mode)));
        }

        public void notifyTimeShiftStatusChanged(int status) {
            events.post(view -> view.timeShiftStatus(status));
        }

        public void notifyTrackSelected(int type, String trackId) {
            events.post(view -> view.trackSelected(type, trackId));
        }

        public void notifyTracksChanged(List<TvTrackInfo> tracks) {
            List<TvTrackInfo> copy = new ArrayList<>(tracks);
            events.post(view -> view.tracksChanged(copy));
        }

        public void notifyTuned(Uri channelUri) {
            events.post(view -> {
                view.callback((cb, id) -> cb.onTuned(id, channelUri));
                view.interactive(app -> app.onTuned(channelUri));
            });
        }

        public void notifyTvMessage(int type, Bundle data) {
            Bundle copy = new Bundle(data);
            events.post(view -> {
                view.callback((cb, id) -> cb.onTvMessage(id, type, copy));
                view.interactive(app -> app.onTvMessage(type, copy));
            });
        }

        public void notifyVideoAvailable() {
            events.post(view -> {
                view.callback(TvView.TvInputCallback::onVideoAvailable);
                view.interactive(app -> app.onVideoAvailable());
            });
        }

        public void notifyVideoFreezeUpdated(boolean frozen) {
            events.post(view -> {
                view.callback((cb, id) -> cb.onVideoFreezeUpdated(id, frozen));
                view.interactive(app -> app.onVideoFreezeUpdated(frozen));
            });
        }

        public void notifyVideoUnavailable(int reason) {
            events.post(view -> {
                view.callback((cb, id) -> cb.onVideoUnavailable(id, reason));
                view.interactive(app -> app.onVideoUnavailable(reason));
            });
        }

        public void onAdBufferReady(android.media.tv.AdBuffer arg0) {  }
        public void onAppPrivateCommand(String arg0, android.os.Bundle arg1) {  }
        public android.view.View onCreateOverlayView() { return null; }
        public boolean onGenericMotionEvent(android.view.MotionEvent arg0) { return false; }
        public boolean onKeyDown(int arg0, android.view.KeyEvent arg1) { return false; }
        public boolean onKeyLongPress(int arg0, android.view.KeyEvent arg1) { return false; }
        public boolean onKeyMultiple(int arg0, int arg1, android.view.KeyEvent arg2) { return false; }
        public boolean onKeyUp(int arg0, android.view.KeyEvent arg1) { return false; }
        public void onOverlayViewSizeChanged(int arg0, int arg1) {  }
        public abstract void onRelease();
        public void onRemoveBroadcastInfo(int arg0) {  }
        public void onRequestAd(android.media.tv.AdRequest arg0) {  }
        public void onRequestBroadcastInfo(android.media.tv.BroadcastInfoRequest arg0) {  }
        public void onResumePlayback() {  }
        public boolean onSelectAudioPresentation(int arg0, int arg1) { return false; }
        public boolean onSelectTrack(int arg0, String arg1) { return false; }
        public abstract void onSetCaptionEnabled(boolean arg0);
        public void onSetInteractiveAppNotificationEnabled(boolean arg0) {  }
        public abstract void onSetStreamVolume(float arg0);
        public abstract boolean onSetSurface(android.view.Surface arg0);
        public void onSetTvMessageEnabled(int arg0, boolean arg1) {  }
        public void onStopPlayback(int arg0) {  }
        public void onSurfaceChanged(int arg0, int arg1, int arg2) {  }
        public long onTimeShiftGetCurrentPosition() { return Long.MIN_VALUE; }
        public long onTimeShiftGetStartPosition() { return Long.MIN_VALUE; }
        public void onTimeShiftPause() {  }
        public void onTimeShiftPlay(android.net.Uri arg0) {  }
        public void onTimeShiftResume() {  }
        public void onTimeShiftSeekTo(long arg0) {  }
        public void onTimeShiftSetMode(int arg0) {  }
        public void onTimeShiftSetPlaybackParams(android.media.PlaybackParams arg0) {  }
        public boolean onTouchEvent(android.view.MotionEvent arg0) { return false; }
        public boolean onTrackballEvent(android.view.MotionEvent arg0) { return false; }
        public abstract boolean onTune(android.net.Uri arg0);
        public boolean onTune(android.net.Uri arg0, android.os.Bundle arg1) { return onTune(arg0); }
        public void onTvAdSessionData(String arg0, android.os.Bundle arg1) {  }
        public void onTvMessage(int arg0, android.os.Bundle arg1) {  }
        public void onUnblockContent(android.media.tv.TvContentRating arg0) {  }
        /** @hide */
        public void onSetVideoFrozen(boolean frozen) {}
    }
}
