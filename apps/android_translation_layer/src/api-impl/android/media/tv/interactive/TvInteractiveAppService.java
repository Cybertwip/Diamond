package android.media.tv.interactive;

import android.graphics.Rect;
import android.media.tv.TvServiceConnection;
import android.media.tv.TvSurface;
import android.media.tv.interactive.TvInteractiveAppView.TvInteractiveAppCallback;
import android.net.Uri;
import android.os.Bundle;

import java.util.function.BiConsumer;

public abstract class TvInteractiveAppService extends android.app.Service {
    public TvInteractiveAppService()  {}
    public final void notifyStateChanged(int type, int state, int error) {
        String id = new android.content.ComponentName(this, getClass()).flattenToShortString();
        new android.os.Handler(getMainLooper()).post(
                () -> TvInteractiveAppManager.stateChanged(id, type, state, error));
    }
    public void onAppLinkCommand(android.os.Bundle arg0) {  }
    public final android.os.IBinder onBind(android.content.Intent intent) {
        return TvServiceConnection.endpoint(this);
    }
    public abstract android.media.tv.interactive.TvInteractiveAppService.Session onCreateSession(String arg0, int arg1);
    public void onRegisterAppLinkInfo(android.media.tv.interactive.AppLinkInfo arg0) {  }
    public void onUnregisterAppLinkInfo(android.media.tv.interactive.AppLinkInfo arg0) {  }
    public static final String COMMAND_PARAMETER_KEY_CHANGE_CHANNEL_QUIETLY = "command_change_channel_quietly";
    public static final String COMMAND_PARAMETER_KEY_CHANNEL_URI = "command_channel_uri";
    public static final String COMMAND_PARAMETER_KEY_INPUT_ID = "command_input_id";
    public static final String COMMAND_PARAMETER_KEY_PLAYBACK_PARAMS = "command_playback_params";
    public static final String COMMAND_PARAMETER_KEY_PROGRAM_URI = "command_program_uri";
    public static final String COMMAND_PARAMETER_KEY_STOP_MODE = "command_stop_mode";
    public static final String COMMAND_PARAMETER_KEY_TIME_POSITION = "command_time_position";
    public static final String COMMAND_PARAMETER_KEY_TIME_SHIFT_MODE = "command_time_shift_mode";
    public static final String COMMAND_PARAMETER_KEY_TRACK_ID = "command_track_id";
    public static final String COMMAND_PARAMETER_KEY_TRACK_TYPE = "command_track_type";
    public static final String COMMAND_PARAMETER_KEY_VOLUME = "command_volume";
    public static final int COMMAND_PARAMETER_VALUE_STOP_MODE_BLANK = 1; // 0x1;
    public static final int COMMAND_PARAMETER_VALUE_STOP_MODE_FREEZE = 2; // 0x2;
    public static final String PLAYBACK_COMMAND_TYPE_SELECT_TRACK = "select_track";
    public static final String PLAYBACK_COMMAND_TYPE_SET_STREAM_VOLUME = "set_stream_volume";
    public static final String PLAYBACK_COMMAND_TYPE_STOP = "stop";
    public static final String PLAYBACK_COMMAND_TYPE_TUNE = "tune";
    public static final String PLAYBACK_COMMAND_TYPE_TUNE_NEXT = "tune_next";
    public static final String PLAYBACK_COMMAND_TYPE_TUNE_PREV = "tune_previous";
    public static final String SERVICE_INTERFACE = "android.media.tv.interactive.TvInteractiveAppService";
    public static final String SERVICE_META_DATA = "android.media.tv.interactive.app";
    public static final String TIME_SHIFT_COMMAND_TYPE_PAUSE = "pause";
    public static final String TIME_SHIFT_COMMAND_TYPE_PLAY = "play";
    public static final String TIME_SHIFT_COMMAND_TYPE_RESUME = "resume";
    public static final String TIME_SHIFT_COMMAND_TYPE_SEEK_TO = "seek_to";
    public static final String TIME_SHIFT_COMMAND_TYPE_SET_MODE = "set_mode";
    public static final String TIME_SHIFT_COMMAND_TYPE_SET_PLAYBACK_PARAMS = "set_playback_params";

    public abstract static class Session implements android.view.KeyEvent.Callback {
        final TvServiceConnection.Events<TvSurface.Client<TvInteractiveAppCallback>> events =
                new TvServiceConnection.Events<>();
        private volatile boolean mediaEnabled;

        public Session(android.content.Context context) {}

        private void request(BiConsumer<TvInteractiveAppCallback, String> event) {
            events.post(client -> client.dispatch(event));
        }

        public boolean isMediaViewEnabled() {
            return mediaEnabled;
        }

        public void setMediaViewEnabled(boolean enabled) {
            if (mediaEnabled == enabled) return;
            mediaEnabled = enabled;
            events.post(client -> client.surface.setEnabled(enabled));
        }

        public void layoutSurface(int left, int top, int right, int bottom) {
            Rect frame = TvSurface.frame(left, top, right, bottom);
            events.post(client -> client.surface.setFrame(frame));
        }

        public void notifySessionStateChanged(int state, int error) {
            request((callback, id) -> callback.onStateChanged(id, state, error));
        }

        public void onAdBufferConsumed(android.media.tv.AdBuffer arg0) {  }
        public void onAdResponse(android.media.tv.AdResponse arg0) {  }
        public void onAvailableSpeeds(float[] arg0) {  }
        public void onBroadcastInfoResponse(android.media.tv.BroadcastInfoResponse arg0) {  }
        public void onCertificate(String arg0, int arg1, android.net.http.SslCertificate arg2) {  }
        public void onContentAllowed() {  }
        public void onContentBlocked(android.media.tv.TvContentRating arg0) {  }
        public void onCreateBiInteractiveAppRequest(android.net.Uri arg0, android.os.Bundle arg1) {  }
        public android.view.View onCreateMediaView() { return null; }
        public void onCurrentChannelLcn(int arg0) {  }
        public void onCurrentChannelUri(android.net.Uri arg0) {  }
        public void onCurrentTvInputId(String arg0) {  }
        public void onCurrentVideoBounds(android.graphics.Rect arg0) {  }
        public void onDestroyBiInteractiveAppRequest(String arg0) {  }
        public void onError(String arg0, android.os.Bundle arg1) {  }
        public boolean onGenericMotionEvent(android.view.MotionEvent arg0) { return false; }
        public boolean onKeyDown(int arg0, android.view.KeyEvent arg1) { return false; }
        public boolean onKeyLongPress(int arg0, android.view.KeyEvent arg1) { return false; }
        public boolean onKeyMultiple(int arg0, int arg1, android.view.KeyEvent arg2) { return false; }
        public boolean onKeyUp(int arg0, android.view.KeyEvent arg1) { return false; }
        public void onMediaViewSizeChanged(int arg0, int arg1) {  }
        public void onRecordingConnectionFailed(String arg0, String arg1) {  }
        public void onRecordingDisconnected(String arg0, String arg1) {  }
        public void onRecordingError(String arg0, int arg1) {  }
        public void onRecordingScheduled(String arg0, String arg1) {  }
        public void onRecordingStarted(String arg0, String arg1) {  }
        public void onRecordingStopped(String arg0) {  }
        public void onRecordingTuned(String arg0, android.net.Uri arg1) {  }
        public abstract void onRelease();
        public void onResetInteractiveApp() {  }
        public void onSelectedTrackInfo(java.util.List<android.media.tv.TvTrackInfo> arg0) {  }
        public abstract boolean onSetSurface(android.view.Surface arg0);
        public void onSetTeletextAppEnabled(boolean arg0) {  }
        public void onSignalStrength(int arg0) {  }
        public void onSigningResult(String arg0, byte[] arg1) {  }
        public void onStartInteractiveApp() {  }
        public void onStopInteractiveApp() {  }
        public void onStreamVolume(float arg0) {  }
        public void onSurfaceChanged(int arg0, int arg1, int arg2) {  }
        public void onTimeShiftCurrentPositionChanged(String arg0, long arg1) {  }
        public void onTimeShiftMode(int arg0) {  }
        public void onTimeShiftPlaybackParams(android.media.PlaybackParams arg0) {  }
        public void onTimeShiftStartPositionChanged(String arg0, long arg1) {  }
        public void onTimeShiftStatusChanged(String arg0, int arg1) {  }
        public boolean onTouchEvent(android.view.MotionEvent arg0) { return false; }
        public void onTrackInfoList(java.util.List<android.media.tv.TvTrackInfo> arg0) {  }
        public void onTrackSelected(int arg0, String arg1) {  }
        public boolean onTrackballEvent(android.view.MotionEvent arg0) { return false; }
        public void onTracksChanged(java.util.List<android.media.tv.TvTrackInfo> arg0) {  }
        public void onTuned(android.net.Uri arg0) {  }
        public void onTvMessage(int arg0, android.os.Bundle arg1) {  }
        public void onTvRecordingInfo(android.media.tv.TvRecordingInfo arg0) {  }
        public void onTvRecordingInfoList(java.util.List<android.media.tv.TvRecordingInfo> arg0) {  }
        public void onVideoAvailable() {  }
        public void onVideoFreezeUpdated(boolean arg0) {  }
        public void onVideoUnavailable(int arg0) {  }
        public void requestCurrentChannelUri() {
            request(TvInteractiveAppCallback::onRequestCurrentChannelUri);
        }

        public void requestCurrentTvInputId() {
            request(TvInteractiveAppCallback::onRequestCurrentTvInputId);
        }

        public void requestCurrentVideoBounds() {
            request(TvInteractiveAppCallback::onRequestCurrentVideoBounds);
        }

        public void requestTrackInfoList() {
            request(TvInteractiveAppCallback::onRequestTrackInfoList);
        }

        public void requestCurrentChannelLcn() {
            request(TvInteractiveAppCallback::onRequestCurrentChannelLcn);
        }

        public void requestStreamVolume() {
            request(TvInteractiveAppCallback::onRequestStreamVolume);
        }

        public void requestTimeShiftMode() {
            request(TvInteractiveAppCallback::onRequestTimeShiftMode);
        }

        public void requestAvailableSpeeds() {
            request(TvInteractiveAppCallback::onRequestAvailableSpeeds);
        }

        public void requestSelectedTrackInfo() {
            request(TvInteractiveAppCallback::onRequestSelectedTrackInfo);
        }

        public void requestSigning(String signingId, String algorithm, String alias, byte[] data) {
            byte[] copy = data.clone();
            request((cb, id) -> cb.onRequestSigning(id, signingId, algorithm, alias, copy));
        }

        public void requestSigning(String signingId, String algorithm, String host, int port, byte[] data) {
            byte[] copy = data.clone();
            request((cb, id) -> cb.onRequestSigning(id, signingId, algorithm, host, port, copy));
        }

        public void requestCertificate(String host, int port) {
            request((cb, id) -> cb.onRequestCertificate(id, host, port));
        }

        public void notifyAdBufferReady(android.media.tv.AdBuffer buffer) {
            events.postBuffer(buffer, (client, copy) ->
                    client.input(input -> input.onAdBufferReady(copy)));
        }

        public void requestBroadcastInfo(android.media.tv.BroadcastInfoRequest request) {
            events.post(client -> client.input(input -> input.onRequestBroadcastInfo(request)));
        }

        public void removeBroadcastInfo(int requestId) {
            events.post(client -> client.input(input -> input.onRemoveBroadcastInfo(requestId)));
        }

        public void requestAd(android.media.tv.AdRequest request) {
            events.post(client -> client.input(input -> input.onRequestAd(request)));
        }

        public final void notifyBiInteractiveAppCreated(Uri uri, String appId) {
            request((cb, id) -> cb.onBiInteractiveAppCreated(id, uri, appId));
        }

        public final void notifyTeletextAppStateChanged(int state) {
            request((cb, id) -> cb.onTeletextAppStateChanged(id, state));
        }

        public void requestStartRecording(String requestId, Uri programUri) {
            request((cb, id) -> cb.onRequestStartRecording(id, requestId, programUri));
        }

        public void requestStopRecording(String recordingId) {
            request((cb, id) -> cb.onRequestStopRecording(id, recordingId));
        }

        public void requestScheduleRecording(String requestId, String inputId, Uri channelUri,
                Uri programUri, Bundle params) {
            Bundle copy = new Bundle(params);
            request((cb, id) -> cb.onRequestScheduleRecording(id, requestId, inputId,
                    channelUri, programUri, copy));
        }

        public void requestScheduleRecording(String requestId, String inputId, Uri channelUri,
                long start, long duration, int repeatDays, Bundle params) {
            Bundle copy = new Bundle(params);
            request((cb, id) -> cb.onRequestScheduleRecording(id, requestId, inputId,
                    channelUri, start, duration, repeatDays, copy));
        }

        public void requestTvRecordingInfo(String recordingId) {
            request((cb, id) -> cb.onRequestTvRecordingInfo(id, recordingId));
        }

        public void requestTvRecordingInfoList(int type) {
            request((cb, id) -> cb.onRequestTvRecordingInfoList(id, type));
        }

        public void setTvRecordingInfo(String recordingId, android.media.tv.TvRecordingInfo info) {
            request((cb, id) -> cb.onSetTvRecordingInfo(id, recordingId, info));
        }

        public void sendPlaybackCommandRequest(String command, Bundle params) {
            Bundle copy = params == null ? null : new Bundle(params);
            request((cb, id) -> cb.onPlaybackCommandRequest(id, command, copy));
        }

        public void sendTimeShiftCommandRequest(String command, Bundle params) {
            Bundle copy = params == null ? null : new Bundle(params);
            request((cb, id) -> cb.onTimeShiftCommandRequest(id, command, copy));
        }

        public void setVideoBounds(Rect bounds) {
            Rect copy = new Rect(bounds);
            request((cb, id) -> cb.onSetVideoBounds(id, copy));
        }
    }
}
