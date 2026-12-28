// SPDX-License-Identifier: GPL-3.0-only
package android.view.accessibility;

import android.content.res.Resources;
import android.os.Bundle;
import android.os.Handler;
import android.view.View;
import android.view.ViewGroup;
import java.lang.ref.WeakReference;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Predicate;
import java.util.function.Supplier;

import static android.view.accessibility.AccessibilityNodeProvider.HOST_VIEW_ID;

/**
 * The six in-process operations of AOSP DirectAccessibilityConnection. Each opt-in
 * belongs to one attached view root. No service, window enumeration or IPC is involved.
 */
public final class AccessibilityInteractionClient {
	private static final AccessibilityInteractionClient sInstance = new AccessibilityInteractionClient();
	private static final HashMap<Integer, Connection> connections = new HashMap<>();
	private static int nextId;

	private AccessibilityInteractionClient() {}

	public static AccessibilityInteractionClient getInstance() {
		return sInstance;
	}

	private static synchronized Connection lookup(int id) {
		Connection connection = connections.get(id);
		if (connection != null && connection.get() == null) {
			connections.remove(id);
			return null;
		}
		return connection;
	}

	static boolean isDirect(int id) {
		return id != AccessibilityNodeInfo.UNDEFINED_CONNECTION_ID && lookup(id) != null;
	}

	public static synchronized boolean hasAnyDirectConnection() {
		if (connections.isEmpty()) return false;
		connections.values().removeIf(connection -> connection.get() == null);
		return !connections.isEmpty();
	}

	private static Connection forRoot(View root) {
		Connection connection;
		synchronized (AccessibilityInteractionClient.class) {
			for (Connection existing : connections.values()) {
				if (existing.get() == root) return existing;
			}
			connection = new Connection(root, nextId++);
			connections.put(connection.id, connection);
		}
		root.addOnAttachStateChangeListener(connection);
		return connection;
	}

	static int connect(View view, AccessibilityNodeInfo node) {
		return onViewThread(view, AccessibilityNodeInfo.UNDEFINED_CONNECTION_ID, () -> {
			View root = view.getRootView();
			if (!root.isAttachedToWindow() || !view.isAttachedToWindow()) {
				return AccessibilityNodeInfo.UNDEFINED_CONNECTION_ID;
			}
			Connection connection = forRoot(root);
			if (node.getWindowId() == root.getAccessibilityWindowId()) {
				int sourceId = AccessibilityNodeInfo.getAccessibilityViewId(node.getSourceNodeId());
				View source = view.getAccessibilityViewId() == sourceId ? view : connection.find(sourceId);
				if (connection.visible(source)) {
					connection.remember(source);
					connection.addLinks(source, node);
				}
			}
			return connection.id;
		});
	}

	/* Queries may originate on a worker. Never hold the connection lock while
	 * waiting on the view thread or entering an app-provided callback. */
	private static <T> T onViewThread(View view, T unavailable, Supplier<T> operation) {
		Handler handler = view.getHandler();
		if (handler == null) return unavailable;
		if (handler.getLooper().isCurrentThread()) return operation.get();
		FutureTask<T> task = new FutureTask<>(operation::get);
		if (!handler.post(task)) return unavailable;
		try {
			return task.get(5, TimeUnit.SECONDS);
		} catch (InterruptedException interrupted) {
			Thread.currentThread().interrupt();
		} catch (TimeoutException timeout) {
			// Same bound as AccessibilityInteractionClient.TIMEOUT_INTERACTION_MILLIS.
		} catch (ExecutionException failure) {
			Throwable cause = failure.getCause();
			if (cause instanceof RuntimeException) throw (RuntimeException)cause;
			if (cause instanceof Error) throw (Error)cause;
			throw new IllegalStateException(cause);
		}
		task.cancel(false);
		handler.removeCallbacks(task);
		return unavailable;
	}

	private static final class Connection extends WeakReference<View> implements View.OnAttachStateChangeListener {
		final int id;
		/* Cache only weak view identities. A query always reads live state. */
		final HashMap<Integer, WeakReference<View>> views = new HashMap<>();

		Connection(View root, int id) {
			super(root);
			this.id = id;
		}

		@Override public void onViewAttachedToWindow(View view) {
			views.clear();
		}

		@Override public void onViewDetachedFromWindow(View view) {
			synchronized (AccessibilityInteractionClient.class) {
				connections.remove(id);
			}
			view.removeOnAttachStateChangeListener(this);
			clear();
		}

		boolean visible(View view) {
			return view != null && view.getRootView() == get() && view.isAttachedToWindow()
					&& view.getWindowVisibility() == View.VISIBLE && view.isShown()
					&& !view.isAccessibilityDataSensitive();
		}

		void remember(View view) {
			if (views.size() >= 256) views.clear();
			views.put(view.getAccessibilityViewId(), new WeakReference<>(view));
		}

		View find(int viewId) {
			if (viewId == AccessibilityNodeInfo.ROOT_ITEM_ID) return get();
			WeakReference<View> ref = views.get(viewId);
			View cached = ref == null ? null : ref.get();
			if (visible(cached) && cached.getAccessibilityViewId() == viewId) return cached;
			View target = walk(get(), view -> view.getAccessibilityViewId() == viewId);
			if (target != null) remember(target);
			return target;
		}

		/* Depth-first in view order. Virtual descendants belong to their provider. */
		View walk(View start, Predicate<View> visitor) {
			ArrayDeque<View> stack = new ArrayDeque<>();
			if (start != null) stack.push(start);
			while (!stack.isEmpty()) {
				View view = stack.pop();
				if (!visible(view)) continue;
				if (visitor.test(view)) return view;
				if (view instanceof ViewGroup && view.getAccessibilityNodeProvider() == null) {
					ViewGroup group = (ViewGroup)view;
					for (int i = group.getChildCount() - 1; i >= 0; i--) {
						stack.push(group.getChildAt(i));
					}
				}
			}
			return null;
		}

		/* Direct connections request FLAG_INCLUDE_NOT_IMPORTANT_VIEWS and FLAG_REPORT_VIEW_IDS.
		 * ATL has no ViewRootImpl fetch flags, so apply these to the direct snapshot only. */
		void addLinks(View view, AccessibilityNodeInfo info) {
			if (AccessibilityNodeInfo.getVirtualDescendantId(info.getSourceNodeId()) != HOST_VIEW_ID
					|| view.getAccessibilityNodeProvider() != null) return;
			if (view.getParent() instanceof View) {
				View parent = (View)view.getParent();
				int parentId = AccessibilityNodeInfo.getAccessibilityViewId(info.getParentNodeId());
				android.view.ViewParent reported = view.getParentForAccessibility();
				if (parentId == AccessibilityNodeInfo.UNDEFINED_ITEM_ID ||
						(reported instanceof View && parentId == ((View)reported).getAccessibilityViewId())) {
					info.setParent(parent);
					remember(parent);
				}
			}
			if (view instanceof ViewGroup && info.getChildCount() == 0) {
				ViewGroup group = (ViewGroup)view;
				for (int i = 0; i < group.getChildCount(); i++) {
					View child = group.getChildAt(i);
					if (!visible(child)) continue;
					info.addChild(child);
					remember(child);
				}
			}
			if (view.getId() != View.NO_ID && info.getViewIdResourceName() == null) {
				try {
					info.setViewIdResourceName(view.getResources().getResourceName(view.getId()));
				} catch (Resources.NotFoundException ignored) {
					// Runtime-assigned IDs have no resource name.
				}
			}
		}

		AccessibilityNodeInfo result(View host, AccessibilityNodeInfo source) {
			if (source == null || !visible(host) || source.isAccessibilityDataSensitive()
					|| source.getWindowId() != host.getAccessibilityWindowId()
					|| AccessibilityNodeInfo.getAccessibilityViewId(source.getSourceNodeId()) != host.getAccessibilityViewId()) {
				return null;
			}
			// A provider may retain its mutable node. Only seal our copy.
			AccessibilityNodeInfo info = new AccessibilityNodeInfo(source);
			info.setSealed(false);
			addLinks(host, info);
			info.setConnectionId(id);
			info.setSealed(true);
			return info;
		}

		AccessibilityNodeInfo snapshot(View host) {
			return visible(host) ? result(host, host.createAccessibilityNodeInfo()) : null;
		}
	}

	private interface Query<T> {
		T apply(Connection connection, View host, int virtualId);
	}

	private static <T> T query(int id, int windowId, long nodeId, T unavailable, Query<T> operation) {
		Connection connection = lookup(id);
		View root = connection == null ? null : connection.get();
		if (root == null) return unavailable;
		return onViewThread(root, unavailable, () -> {
			if (!connection.visible(root) || windowId != root.getAccessibilityWindowId()) return unavailable;
			View host = connection.find(AccessibilityNodeInfo.getAccessibilityViewId(nodeId));
			int virtualId = AccessibilityNodeInfo.getVirtualDescendantId(nodeId);
			if (host == null || (virtualId != HOST_VIEW_ID && host.getAccessibilityNodeProvider() == null)) return unavailable;
			return operation.apply(connection, host, virtualId);
		});
	}

	public AccessibilityNodeInfo findFocus(int id, int windowId, long nodeId, int focusType) {
		return query(id, windowId, nodeId, null, (connection, host, virtualId) -> {
			if (focusType == AccessibilityNodeInfo.FOCUS_INPUT) {
				View focused = host.findFocus();
				if (!connection.visible(focused)) return null;
				AccessibilityNodeProvider provider = focused.getAccessibilityNodeProvider();
				AccessibilityNodeInfo info = provider == null ? null : provider.findFocus(focusType);
				return info == null ? connection.snapshot(focused) : connection.result(focused, info);
			}
			AccessibilityNodeInfo[] result = new AccessibilityNodeInfo[1];
			connection.walk(host, view -> {
				AccessibilityNodeProvider provider = view.getAccessibilityNodeProvider();
				if (provider != null) result[0] = connection.result(view, provider.findFocus(focusType));
				else if (view.isAccessibilityFocused()) result[0] = connection.snapshot(view);
				return result[0] != null;
			});
			return result[0];
		});
	}

	public AccessibilityNodeInfo focusSearch(int id, int windowId, long nodeId, int direction) {
		return query(id, windowId, nodeId, null,
				(connection, host, virtualId) -> connection.snapshot(host.focusSearch(direction)));
	}

	public AccessibilityNodeInfo findAccessibilityNodeInfoByAccessibilityId(int id, int windowId, long nodeId,
			boolean bypassCache, int prefetchFlags, Bundle arguments) {
		return query(id, windowId, nodeId, null, (connection, host, virtualId) -> {
			AccessibilityNodeProvider provider = host.getAccessibilityNodeProvider();
			if (provider == null) return connection.snapshot(host);
			AccessibilityNodeInfo info = provider.createAccessibilityNodeInfo(virtualId);
			if (info == null || AccessibilityNodeInfo.getVirtualDescendantId(info.getSourceNodeId()) != virtualId) return null;
			String key = arguments == null ? null : arguments.getString(AccessibilityNodeInfo.EXTRA_DATA_REQUESTED_KEY);
			if (key != null) provider.addExtraDataToAccessibilityNodeInfo(virtualId, info, key, arguments);
			return connection.result(host, info);
		});
	}

	public boolean performAccessibilityAction(int id, int windowId, long nodeId, int action, Bundle arguments) {
		return query(id, windowId, nodeId, false, (connection, host, virtualId) -> {
			AccessibilityNodeProvider provider = host.getAccessibilityNodeProvider();
			return provider != null ? provider.performAction(virtualId, action, arguments)
					: host.performAccessibilityAction(action, arguments);
		});
	}

	private static boolean contains(CharSequence value, String text) {
		return value != null && value.toString().toLowerCase(Locale.ROOT).contains(text);
	}

	public List<AccessibilityNodeInfo> findAccessibilityNodeInfosByText(int id, int windowId, long nodeId, String text) {
		if (text == null || text.isEmpty()) return Collections.emptyList();
		return query(id, windowId, nodeId, Collections.emptyList(), (connection, host, virtualId) -> {
			ArrayList<AccessibilityNodeInfo> matches = new ArrayList<>();
			String needle = text.toLowerCase(Locale.ROOT);
			connection.walk(host, view -> {
				AccessibilityNodeProvider provider = view.getAccessibilityNodeProvider();
				if (provider != null) {
					List<AccessibilityNodeInfo> nodes = provider.findAccessibilityNodeInfosByText(
							text, view == host ? virtualId : HOST_VIEW_ID);
					if (nodes != null) for (AccessibilityNodeInfo node : nodes) {
						AccessibilityNodeInfo info = connection.result(view, node);
						if (info != null) matches.add(info);
					}
				} else {
					AccessibilityNodeInfo info = view.createAccessibilityNodeInfo();
					if (info != null && (contains(info.getText(), needle) || contains(info.getContentDescription(), needle))) {
						AccessibilityNodeInfo match = connection.result(view, info);
						if (match != null) matches.add(match);
					}
				}
				return false;
			});
			return matches;
		});
	}

	public List<AccessibilityNodeInfo> findAccessibilityNodeInfosByViewId(int id, int windowId, long nodeId, String viewId) {
		if (viewId == null || viewId.isEmpty()) return Collections.emptyList();
		return query(id, windowId, nodeId, Collections.emptyList(), (connection, host, virtualId) -> {
			int target = host.getResources().getIdentifier(viewId, null, null);
			if (target <= 0) return Collections.emptyList();
			ArrayList<AccessibilityNodeInfo> matches = new ArrayList<>();
			connection.walk(host, view -> {
				if (view.getId() == target) {
					AccessibilityNodeInfo info = connection.snapshot(view);
					if (info != null) matches.add(info);
				}
				return false;
			});
			return matches;
		});
	}

	public void clearCache(int id) {
		Connection connection = lookup(id);
		View root = connection == null ? null : connection.get();
		if (root != null) onViewThread(root, null, () -> {
			connection.views.clear();
			return null;
		});
	}

	// DirectAccessibilityConnection does not expose a service's windows or resolve Binder leashes.
	public AccessibilityNodeInfo findAccessibilityNodeInfoByAccessibilityId(int connectionId, android.os.IBinder leashToken,
			long accessibilityNodeId, boolean bypassCache, int prefetchFlags, Bundle arguments) {
		return null;
	}

	public AccessibilityWindowInfo getWindow(int connectionId, int accessibilityWindowId) {
		return getWindow(connectionId, accessibilityWindowId, false);
	}

	public AccessibilityWindowInfo getWindow(int connectionId, int accessibilityWindowId, boolean bypassCache) {
		return null;
	}
}
