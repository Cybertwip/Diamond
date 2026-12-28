package android.view.autofill;

import android.content.ComponentName;
import android.graphics.Rect;
import android.view.View;
import java.lang.ref.WeakReference;

/**
 * An autofill session belongs to one client. ATL does not select a system autofill
 * provider. Without an explicitly bound client, never retain a view or read its text.
 */
public class AutofillManager {
	public static abstract class AutofillCallback {
		public static final int EVENT_INPUT_SHOWN = 1;
		public static final int EVENT_INPUT_HIDDEN = 2;
		public static final int EVENT_INPUT_UNAVAILABLE = 3;

		public void onAutofillEvent(View view, int event) {}
		public void onAutofillEvent(View view, int virtualId, int event) {}
	}

	/** @hide In-process host for an editor that provides its own autofill UI. */
	public interface AutofillClient {
		ComponentName getAutofillServiceComponentName();
		AutofillId autofillClientGetNextAutofillId();
		boolean request(AutofillId id, Rect bounds, boolean manual);
		void update(AutofillId id, AutofillValue value);
		void visibilityChanged(AutofillId id, boolean visible);
		void hide(AutofillId id);
		void finish(boolean save);
		void disableAutofillServices();
	}

	private final AutofillClient client;
	private AutofillCallback callback;
	private WeakReference<View> focused;
	private AutofillId focusedId;
	private boolean session;
	private boolean shown;

	public AutofillManager() {
		this(null);
	}

	/** @hide */
	public AutofillManager(AutofillClient client) {
		this.client = client;
	}

	public void registerCallback(AutofillCallback callback) {
		if (callback != null && isAutofillSupported()) this.callback = callback;
	}

	public void unregisterCallback(AutofillCallback callback) {
		if (this.callback == callback) this.callback = null;
	}

	private static void dispatch(AutofillCallback callback, View view, AutofillId id, int event) {
		if (callback == null || view == null) return;
		if (id.isVirtualInt()) callback.onAutofillEvent(view, id.getVirtualChildIntId(), event);
		else callback.onAutofillEvent(view, event);
	}

	private void enter(View view, AutofillId id, Rect bounds, boolean manual) {
		if (!isEnabled()) {
			dispatch(callback, view, id, AutofillCallback.EVENT_INPUT_UNAVAILABLE);
			return;
		}
		if (focusedId != null) {
			if (!manual && focused.get() == view && focusedId.equals(id)) return;
			exit();
		}
		focused = new WeakReference<>(view);
		focusedId = id;
		session = true;
		boolean result = client.request(id, bounds == null ? null : new Rect(bounds), manual);
		if (focusedId != id) return; // A client can finish the session synchronously.
		shown = result;
		dispatch(callback, view, id, shown ? AutofillCallback.EVENT_INPUT_SHOWN
				: AutofillCallback.EVENT_INPUT_UNAVAILABLE);
	}

	private void exit() {
		if (focusedId == null) return;
		AutofillId id = focusedId;
		View view = focused.get();
		boolean wasShown = shown;
		focusedId = null;
		focused = null;
		shown = false;
		if (wasShown) {
			client.hide(id);
			dispatch(callback, view, id, AutofillCallback.EVENT_INPUT_HIDDEN);
		}
	}

	public void notifyViewEntered(View view, int id, Rect bounds) {
		if (client != null) enter(view, new AutofillId(view.getAutofillId(), id), bounds, false);
	}

	public void notifyViewEntered(View view) {
		if (client != null) enter(view, view.getAutofillId(), null, false);
	}

	public void notifyViewExited(View view) {
		if (focusedId != null && focusedId.isNonVirtual() && focused.get() == view) exit();
	}

	public void notifyValueChanged(View view) {
		if (session && isEnabled()) client.update(view.getAutofillId(), view.getAutofillValue());
	}

	public void notifyValueChanged(View view, int id, AutofillValue value) {
		if (session && isEnabled()) client.update(new AutofillId(view.getAutofillId(), id), value);
	}

	public void notifyViewExited(View view, int id) {
		if (focusedId != null && focusedId.isVirtualInt() && focusedId.getVirtualChildIntId() == id
				&& focused.get() == view) exit();
	}

	public void notifyViewVisibilityChanged(View view, boolean isVisible) {
		if (!session) return;
		if (!isVisible && focused != null && focused.get() == view) exit();
		if (session) client.visibilityChanged(view.getAutofillId(), isVisible);
	}

	public void notifyViewVisibilityChanged(View view, int virtualId, boolean isVisible) {
		if (!session) return;
		if (!isVisible) notifyViewExited(view, virtualId);
		if (session) client.visibilityChanged(new AutofillId(view.getAutofillId(), virtualId), isVisible);
	}

	public void requestAutofill(View view) {
		if (client != null) enter(view, view.getAutofillId(), null, true);
	}

	public void requestAutofill(View view, int virtualId, Rect absBounds) {
		if (client != null) enter(view, new AutofillId(view.getAutofillId(), virtualId), absBounds, true);
	}

	private void finish(boolean save) {
		if (!session) return;
		session = false;
		exit();
		client.finish(save);
	}

	public void commit() { finish(true); }
	public void cancel() { finish(false); }

	public boolean isEnabled() {
		return isAutofillSupported() && hasEnabledAutofillServices();
	}

	public boolean hasEnabledAutofillServices() {
		return getAutofillServiceComponentName() != null;
	}

	public void disableAutofillServices() {
		if (!hasEnabledAutofillServices()) return;
		cancel();
		client.disableAutofillServices();
	}

	public ComponentName getAutofillServiceComponentName() {
		return client == null ? null : client.getAutofillServiceComponentName();
	}

	public boolean isAutofillSupported() {
		return client != null;
	}

	public AutofillId getNextAutofillId() {
		return client == null ? null : client.autofillClientGetNextAutofillId();
	}

	public static final String ANY_HINT = "any";
}
