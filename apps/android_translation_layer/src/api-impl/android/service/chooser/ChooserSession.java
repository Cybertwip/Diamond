/*
 * Copyright 2025 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package android.service.chooser;

import android.annotation.IntDef;
import android.annotation.NonNull;
import android.annotation.Nullable;
import android.content.Intent;
import android.graphics.Rect;
import android.os.Binder;
import android.os.IBinder;

import com.android.internal.annotations.GuardedBy;

import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.util.Collection;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.Executor;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Consumer;

/**
 * A class that represents an interactive Chooser session.
 * <p>A {@link StateListener} callback can be used to receive updates about the
 * session and communication from Chooser.</p>
 *
 * @see ChooserManager
 */
public final class ChooserSession {
    /**
     * @hide
     */
    public static final String EXTRA_CHOOSER_SESSION =
            "com.android.extra.EXTRA_CHOOSER_INTERACTIVE_CALLBACK";

    /**
     * The initial state: the session is initialized but the Chooser has not yet connected.
     */
    public static final int STATE_INITIALIZED = 0;
    /**
     * The chooser is connected and can be updated.
     */
    public static final int STATE_STARTED = 1;
    /**
     * The session is closed by either side.
     */
    public static final int STATE_CLOSED = 2;

    /** @hide */
    @IntDef(prefix = { "STATE_" }, value = {
            STATE_INITIALIZED,
            STATE_STARTED,
            STATE_CLOSED,
    })
    @Retention(RetentionPolicy.SOURCE)
    public @interface State {}

    /**
     * A callback interface for Chooser session state updates.
     */
    public interface StateListener {
        /**
         * Gets invoked when ChooserManager lifecycle state has changed.
         */
        void onStateChanged(@State int state);

        /**
         * Gets invoked when the Chooser bounds are changed. The rect parameter represents Chooser
         * window bounds in pixels.
         */
        void onBoundsChanged(@NonNull Rect bounds);
    }

    private final ChooserSessionImpl mChooserSession = new ChooserSessionImpl();
    private final ChooserSessionToken mToken = new ChooserSessionToken(mChooserSession);

    /*package*/ ChooserSession() {}

    /** @hide */
    /*package*/ IBinder getBinder() {
        return mChooserSession;
    }

    /**
     * Returns this session's token. A token serves as a session identifier and can be used to
     * retrieve an active session from the {@link ChooserManager}.
     */
    @NonNull
    public ChooserSessionToken getToken() {
        return mToken;
    }

    /**
     * @return current session state.
     *
     * @see ChooserSession#STATE_INITIALIZED
     * @see ChooserSession#STATE_STARTED
     * @see ChooserSession#STATE_CLOSED
     */
    @State
    public int getState() {
        return mChooserSession.getState();
    }

    /**
     * Terminates the session and closes Chooser.
     */
    public void endSession() {
        mChooserSession.close();
    }

    /**
     * Updates the chooser intent in an active Chooser session, causing Chooser to refresh its state
     * and targets.
     * <p>
     * Only updates to the following extras in the provided intent are respected:
     * <ul>
     * <li>{@link Intent#EXTRA_INTENT}</li>
     * <li>{@link Intent#EXTRA_EXCLUDE_COMPONENTS}</li>
     * <li>{@link Intent#EXTRA_CHOOSER_TARGETS}</li>
     * <li>{@link Intent#EXTRA_ALTERNATE_INTENTS}</li>
     * <li>{@link Intent#EXTRA_REPLACEMENT_EXTRAS}</li>
     * <li>{@link Intent#EXTRA_INITIAL_INTENTS}</li>
     * <li>{@link Intent#EXTRA_CHOOSER_RESULT_INTENT_SENDER}</li>
     * <li>{@link Intent#EXTRA_CHOOSER_REFINEMENT_INTENT_SENDER}</li>
     * </ul>
     * This method is a no-op if the session is not in the {@link #STATE_STARTED} state.
     *
     * @param intent The new intent to apply to the session.
     */
    public void updateIntent(@NonNull Intent intent) {
        Objects.requireNonNull(intent, "intent should not be null");
        Controller controller = mChooserSession.controller();
        if (controller != null)
            controller.updateIntent(new Intent(intent));
    }

    /**
     * Sets the minimized state of the Chooser UI.
     * <p>
     * Passing {@code true} requests that the Chooser minimize to its smallest footprint
     * to yield screen space for the calling application. This state is temporary and can be
     * overridden by any direct user interaction with the Chooser (e.g., dragging the share sheet).
     *
     * @param isMinimized {@code true} to request that the Chooser be minimized;
     * {@code false} to restore it to its standard layout.
     *
     * @hide
     */
    public void setMinimized(boolean isMinimized) {
        mChooserSession.setMinimized(isMinimized);
    }

    /**
     * Sets whether the targets in the chooser UI are enabled. By default targets are enabled.
     * <p>
     * This method is primarily intended to allow for managing a transient state,
     * particularly useful during long-running operations. By disabling targets,
     * launching application can prevent unintended interactions.
     * <p>A no-op when the session is not in the {@link #STATE_STARTED}.</p>
     */
    public void setTargetsEnabled(boolean isEnabled) {
        mChooserSession.setTargetsEnabled(isEnabled);
    }

    /**
     * Gets the last bounds reported by the Chooser.
     *
     * @return the most recently reported Chooser bounds, or {@code null} if bounds have not yet
     * been received via {@link ChooserSession.StateListener#onBoundsChanged(Rect)}.
     */
    @Nullable
    public Rect getBounds() {
        return mChooserSession.mBounds.get();
    }

    /**
     * @param listener make sure that the callback is cleared at the end of a component's lifecycle
     * (e.g. Activity) or provide a properly maintained WeakReference wrapper to avoid memory leaks.
     */
    public void addStateListener(
            @NonNull Executor executor, @NonNull StateListener listener) {
        Objects.requireNonNull(executor, "executor should not be null");
        Objects.requireNonNull(listener, "listener should not be null");
        mChooserSession.addStateListener(executor, listener);
    }

    /**
     * Removes a previously added UpdateListener callback.
     */
    public void removeStateListener(@NonNull StateListener listener) {
        Objects.requireNonNull(listener, "listener should not be null");
        mChooserSession.removeStateListener(listener);
    }

    /*package*/ static boolean isSessionBinder(IBinder binder) {
        return binder instanceof ChooserSessionImpl;
    }

    /** @hide A chooser running in the app process can attach to the session token from the intent. */
    public interface Controller {
        void updateIntent(Intent intent);
        void setMinimized(boolean minimized);
        void setTargetsEnabled(boolean enabled);
        void close();
    }

    /** @hide */
    public static boolean attachController(IBinder token, Controller controller) {
        return token instanceof ChooserSessionImpl
                && ((ChooserSessionImpl) token).attach(Objects.requireNonNull(controller));
    }

    private static class ChooserSessionImpl extends Binder {
        @GuardedBy("mStateLock")
        private Controller host;

        boolean attach(Controller controller) {
            synchronized (mStateLock) {
                if (mState != STATE_INITIALIZED)
                    return false;
                host = controller;
                mState = STATE_STARTED;
            }
            notifyListeners(listener -> listener.onStateChanged(STATE_STARTED));
            return true;
        }

        Controller controller() {
            synchronized (mStateLock) {
                return host;
            }
        }
        private final Object mListenerLock = new Object();
        @GuardedBy("mListenerLock")
        private Map<StateListener, UpdateListenerWrapper> mListenerMap = new HashMap<>();

        private final Object mStateLock = new Object();
        @GuardedBy("mStateLock")
        @ChooserSession.State
        private int mState = STATE_INITIALIZED;

        private final AtomicReference<Rect> mBounds = new AtomicReference<>();

        // IChooserControllerCallback.onBoundsChanged
        public void onBoundsChanged(@NonNull Rect bounds) {
            mBounds.set(bounds);
            notifyListeners((listener) -> {
                if (isActive()) {
                    listener.onBoundsChanged(bounds);
                }
            });
        }

        // IChooserControllerCallback.onClosed
        public void onClosed() {
            doClose(true);
        }

        public void close() {
            doClose(false);
        }

        public void setMinimized(boolean isMinimized) {
            Controller current = controller();
            if (current != null)
                current.setMinimized(isMinimized);
        }

        public void setTargetsEnabled(boolean isEnabled) {
            Controller current = controller();
            if (current != null)
                current.setTargetsEnabled(isEnabled);
        }

        @State
        public int getState() {
            synchronized (mStateLock) {
                return mState;
            }
        }

        public void addStateListener(Executor executor, StateListener listener) {
            synchronized (mListenerLock) {
                if (!mListenerMap.containsKey(listener)) {
                    mListenerMap = new HashMap<>(mListenerMap);
                    mListenerMap.put(listener, new UpdateListenerWrapper(listener, executor));
                }
            }
        }

        public void removeStateListener(StateListener listener) {
            synchronized (mListenerLock) {
                if (mListenerMap.containsKey(listener)) {
                    mListenerMap = new HashMap<>(mListenerMap);
                    UpdateListenerWrapper lw = mListenerMap.remove(listener);
                    lw.isSubscribed.set(false);
                }
            }
        }

        private boolean isActive() {
            synchronized (mStateLock) {
                return mState != STATE_CLOSED;
            }
        }

        private void notifyListeners(Consumer<StateListener> block) {
            Collection<UpdateListenerWrapper> listeners;
            synchronized (mListenerLock) {
                listeners = mListenerMap.values();
            }
            final long token = Binder.clearCallingIdentity();
            try {
                for (UpdateListenerWrapper lw : listeners) {
                    lw.executor.execute(() -> {
                        if (lw.isSubscribed.get()) {
                            block.accept(lw.listener);
                        }
                    });
                }
            } finally {
                Binder.restoreCallingIdentity(token);
            }
        }

        private void doClose(boolean isClosedByChooser) {
            boolean wasActive;
            Controller current;
            synchronized (mStateLock) {
                wasActive = mState != STATE_CLOSED;
                mState = STATE_CLOSED;
                current = host;
                host = null;
            }
            if (!isClosedByChooser && current != null)
                current.close();
            if (wasActive && isClosedByChooser) {
                notifyListeners((listener) -> listener.onStateChanged(STATE_CLOSED));
            }
            synchronized (mListenerLock) {
                mListenerMap = Collections.emptyMap();
            }
        }
    }

    private static class UpdateListenerWrapper {
        public final StateListener listener;
        public final Executor executor;
        public final AtomicBoolean isSubscribed = new AtomicBoolean(true);

        UpdateListenerWrapper(StateListener listener, Executor executor) {
            this.listener = listener;
            this.executor = executor;
        }
    }
}
