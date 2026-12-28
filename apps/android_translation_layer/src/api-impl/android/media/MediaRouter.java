package android.media;

import android.content.Context;
import android.graphics.drawable.Drawable;
import android.view.Display;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;

/* AOSP android.media.MediaRouter for one device without remote displays: the system's audio route (the default
 * route, selected initially for audio and video) and the user routes an app adds itself (androidx.mediarouter's
 * SystemMediaRouteProvider publishes its routes that way). ATL discovers no routes: the callbacks hear only of
 * what the app adds, removes or selects. */
public class MediaRouter {
	public static final int ROUTE_TYPE_LIVE_AUDIO = 1 << 0;
	public static final int ROUTE_TYPE_LIVE_VIDEO = 1 << 1;
	public static final int ROUTE_TYPE_REMOTE_DISPLAY = 1 << 2;
	public static final int ROUTE_TYPE_USER = 1 << 23;

	/* AOSP MediaRouter.CALLBACK_FLAG_* */
	public static final int CALLBACK_FLAG_PERFORM_ACTIVE_SCAN = 1 << 0;
	public static final int CALLBACK_FLAG_UNFILTERED_EVENTS = 1 << 1;
	public static final int CALLBACK_FLAG_REQUEST_DISCOVERY = 1 << 2;
	public static final int CALLBACK_FLAG_PASSIVE_DISCOVERY = 1 << 3;

	private final CopyOnWriteArrayList<CallbackInfo> mCallbacks = new CopyOnWriteArrayList<>();
	private final ArrayList<RouteInfo> mRoutes = new ArrayList<>();
	private final ArrayList<RouteCategory> mCategories = new ArrayList<>();
	private final AudioManager mAudio;
	private final RouteInfo mDefaultRoute;
	private RouteInfo mSelectedRoute;

	private static class CallbackInfo {
		int types;
		final Callback cb;

		CallbackInfo(int types, Callback cb) {
			this.types = types;
			this.cb = cb;
		}
	}

	public MediaRouter() {
		this(new AudioManager());
	}

	MediaRouter(AudioManager audio) {
		mAudio = audio;
		RouteCategory system = new RouteCategory(this, "System", ROUTE_TYPE_LIVE_AUDIO | ROUTE_TYPE_LIVE_VIDEO, false);
		mCategories.add(system);
		mDefaultRoute = new RouteInfo(system);
		mDefaultRoute.mName = "Device";
		mDefaultRoute.mSupportedTypes = ROUTE_TYPE_LIVE_AUDIO | ROUTE_TYPE_LIVE_VIDEO;
		mDefaultRoute.mDeviceType = RouteInfo.DEVICE_TYPE_SPEAKER;
		mDefaultRoute.mVolumeHandling = audio.isVolumeFixed()
		    ? RouteInfo.PLAYBACK_VOLUME_FIXED : RouteInfo.PLAYBACK_VOLUME_VARIABLE;
		mRoutes.add(mDefaultRoute);
		mSelectedRoute = mDefaultRoute;
	}

	public RouteInfo getDefaultRoute() {
		return mDefaultRoute;
	}

	public RouteInfo getSelectedRoute(int type) {
		return (mSelectedRoute.mSupportedTypes & type) != 0 || type == 0 ? mSelectedRoute : mDefaultRoute;
	}

	public void selectRoute(int types, RouteInfo route) {
		if (route == null)
			throw new IllegalArgumentException("Route cannot be null.");
		RouteInfo old = mSelectedRoute;
		if (old == route || (types & route.mSupportedTypes) == 0)
			return;
		mSelectedRoute = route;
		for (CallbackInfo ci : mCallbacks) {
			if ((ci.types & old.mSupportedTypes) != 0)
				ci.cb.onRouteUnselected(this, types, old);
			if ((ci.types & route.mSupportedTypes) != 0)
				ci.cb.onRouteSelected(this, types, route);
		}
	}

	public void addCallback(int types, Callback cb) {
		addCallback(types, cb, 0);
	}

	public void addCallback(int types, Callback cb, int flags) {
		if ((flags & CALLBACK_FLAG_UNFILTERED_EVENTS) != 0) types = ~0;
		for (CallbackInfo ci : mCallbacks) {
			if (ci.cb == cb) {
				ci.types |= types;
				return;
			}
		}
		mCallbacks.add(new CallbackInfo(types, cb));
	}

	public void removeCallback(Callback cb) {
		for (CallbackInfo ci : mCallbacks)
			if (ci.cb == cb)
				mCallbacks.remove(ci);
	}

	public RouteCategory createRouteCategory(CharSequence name, boolean isGroupable) {
		return new RouteCategory(this, name, ROUTE_TYPE_USER, isGroupable);
	}

	public RouteCategory createRouteCategory(int nameResId, boolean isGroupable) {
		return new RouteCategory(this, nameResId, ROUTE_TYPE_USER, isGroupable);
	}

	public UserRouteInfo createUserRoute(RouteCategory category) {
		if (category.mRouter != this || category.isSystem()) throw new IllegalArgumentException("category");
		return new UserRouteInfo(category);
	}

	public void addUserRoute(UserRouteInfo info) {
		if (info.mCategory.mRouter != this) throw new IllegalArgumentException("category");
		if (mRoutes.contains(info) || info.mGroup != null) return;
		if (!mCategories.contains(info.mCategory)) mCategories.add(info.mCategory);
		// Groupable routes are published as a group even for the first member.
		RouteInfo published = info.mCategory.mGroupable ? new RouteGroup(info.mCategory) : info;
		published.mSupportedTypes = info.mSupportedTypes;
		mRoutes.add(published);
		for (CallbackInfo ci : mCallbacks)
			if ((ci.types & published.mSupportedTypes) != 0)
				ci.cb.onRouteAdded(this, published);
		if (published instanceof RouteGroup && mRoutes.contains(published))
			((RouteGroup)published).addRoute(info);
	}

	public void removeUserRoute(UserRouteInfo info) {
		if (info.mCategory.mRouter != this) return;
		if (info.mGroup != null) info.mGroup.removeRoute(info);
		else removeRoute(info);
	}

	private void removeRoute(RouteInfo route) {
		if (!mRoutes.remove(route)) return;
		if (mSelectedRoute == route)
			selectRoute(ROUTE_TYPE_LIVE_AUDIO | ROUTE_TYPE_LIVE_VIDEO, mDefaultRoute);
		if (route.mCategory.getRoutes(null).isEmpty()) mCategories.remove(route.mCategory);
		for (CallbackInfo ci : mCallbacks)
			if ((ci.types & route.mSupportedTypes) != 0)
				ci.cb.onRouteRemoved(this, route);
	}

	public void clearUserRoutes() {
		for (RouteInfo r : new ArrayList<>(mRoutes)) {
			if (r instanceof UserRouteInfo) removeUserRoute((UserRouteInfo)r);
			else if (r instanceof RouteGroup) {
				RouteGroup group = (RouteGroup)r;
				for (RouteInfo member : new ArrayList<>(group.mRoutes))
					if (member.mGroup == group) group.removeRoute(member);
			}
		}
	}

	private void changed(RouteInfo route, boolean volume) {
		for (CallbackInfo ci : mCallbacks) {
			if ((ci.types & route.mSupportedTypes) == 0) continue;
			if (volume) ci.cb.onRouteVolumeChanged(this, route);
			else ci.cb.onRouteChanged(this, route);
		}
	}

	public int getRouteCount() {
		return mRoutes.size();
	}

	public RouteInfo getRouteAt(int index) {
		return mRoutes.get(index);
	}

	public int getCategoryCount() {
		return mCategories.size();
	}

	public RouteCategory getCategoryAt(int index) {
		return mCategories.get(index);
	}

	public static class RouteCategory {
		final MediaRouter mRouter;
		final CharSequence mName;
		final int mTypes;
		final boolean mGroupable;
		int mNameResId;

		RouteCategory(MediaRouter router, CharSequence name, int types, boolean groupable) {
			mRouter = router;
			mName = name;
			mTypes = types;
			mGroupable = groupable;
		}

		/* AOSP RouteCategory(int nameResId, ...): the name is looked up in the resources when asked for */
		RouteCategory(MediaRouter router, int nameResId, int types, boolean groupable) {
			mRouter = router;
			mName = null;
			mNameResId = nameResId;
			mTypes = types;
			mGroupable = groupable;
		}

		public CharSequence getName() {
			return getName(android.app.ActivityThread.currentApplication());
		}

		public CharSequence getName(Context context) {
			if (mNameResId != 0) {
				return context.getResources().getText(mNameResId);
			}
			return mName;
		}

		public List<RouteInfo> getRoutes(List<RouteInfo> out) {
			if (out == null)
				out = new ArrayList<>();
			else
				out.clear();
			for (RouteInfo route : mRouter.mRoutes)
				if (route.mCategory == this)
					out.add(route);
			return out;
		}

		public int getSupportedTypes() {
			return mTypes;
		}

		public boolean isGroupable() {
			return mGroupable;
		}

		public boolean isSystem() {
			return mTypes != ROUTE_TYPE_USER;
		}
	}

	public static class RouteInfo {
		public static final int PLAYBACK_TYPE_LOCAL = 0;
		public static final int PLAYBACK_TYPE_REMOTE = 1;
		public static final int PLAYBACK_VOLUME_FIXED = 0;
		public static final int PLAYBACK_VOLUME_VARIABLE = 1;
		public static final int DEVICE_TYPE_UNKNOWN = 0;
		public static final int DEVICE_TYPE_TV = 1;
		public static final int DEVICE_TYPE_SPEAKER = 2;
		public static final int DEVICE_TYPE_BLUETOOTH = 3;

		final RouteCategory mCategory;
		CharSequence mName;
		int mNameResId;
		CharSequence mDescription;
		CharSequence mStatus;
		Object mTag;
		Drawable mIcon;
		RouteGroup mGroup;
		int mSupportedTypes;
		int mPlaybackType = PLAYBACK_TYPE_LOCAL;
		int mPlaybackStream = AudioManager.STREAM_MUSIC;
		int mVolume = 15;
		int mVolumeMax = 15;
		int mVolumeHandling = PLAYBACK_VOLUME_VARIABLE;
		int mDeviceType = DEVICE_TYPE_UNKNOWN;
		boolean mEnabled = true;

		RouteInfo(RouteCategory category) {
			mCategory = category;
		}

		public CharSequence getName() {
			return mNameResId == 0 ? mName : getName(android.app.ActivityThread.currentApplication());
		}

		public CharSequence getName(Context context) {
			return mNameResId == 0 ? mName : context.getText(mNameResId);
		}

		void updated() {
			if (mGroup != null && mGroup != this) mGroup.updateMembers();
			if (mCategory.mRouter.mRoutes.contains(this)) mCategory.mRouter.changed(this, false);
		}

		public CharSequence getDescription() {
			return mDescription;
		}

		public CharSequence getStatus() {
			return mStatus;
		}

		public RouteCategory getCategory() {
			return mCategory;
		}

		public RouteGroup getGroup() {
			return mGroup;
		}

		public Drawable getIconDrawable() {
			return mIcon;
		}

		public Object getTag() {
			return mTag;
		}

		public void setTag(Object tag) {
			mTag = tag;
		}

		public int getSupportedTypes() {
			return mSupportedTypes;
		}

		public int getPlaybackType() {
			return mPlaybackType;
		}

		public int getPlaybackStream() {
			return mPlaybackStream;
		}

		public int getVolume() {
			return mPlaybackType == PLAYBACK_TYPE_LOCAL ? mCategory.mRouter.mAudio.getStreamVolume(mPlaybackStream) : mVolume;
		}

		public int getVolumeMax() {
			return mPlaybackType == PLAYBACK_TYPE_LOCAL ? mCategory.mRouter.mAudio.getStreamMaxVolume(mPlaybackStream) : mVolumeMax;
		}

		public int getVolumeHandling() {
			return mVolumeHandling;
		}

		public int getDeviceType() {
			return mDeviceType;
		}

		public boolean isEnabled() {
			return mEnabled;
		}

		public boolean isConnecting() {
			return false;
		}

		/* like the default route of AOSP without a presentation display (DisplayManager names none) */
		public Display getPresentationDisplay() {
			return null;
		}

		/* the system route's volume is the desktop's; a user route asks its VolumeCallback (UserRouteInfo) */
		public void requestSetVolume(int volume) {
			if (mPlaybackType != PLAYBACK_TYPE_LOCAL || mVolumeHandling == PLAYBACK_VOLUME_FIXED) return;
			int old = getVolume();
			mCategory.mRouter.mAudio.setStreamVolume(mPlaybackStream, Math.max(0, Math.min(volume, getVolumeMax())), 0);
			if (old != getVolume()) mCategory.mRouter.changed(this, true);
		}

		public void requestUpdateVolume(int direction) {
			requestSetVolume(getVolume() + direction);
		}

		@Override
		public String toString() {
			return "RouteInfo{ name=" + mName + ", types=" + mSupportedTypes + " }";
		}
	}

	public static class UserRouteInfo extends RouteInfo {
		VolumeCallback mVolumeCallback;
		RemoteControlClient mRcc;

		UserRouteInfo(RouteCategory category) {
			super(category);
			mSupportedTypes = ROUTE_TYPE_USER;
			mPlaybackType = PLAYBACK_TYPE_REMOTE;
			mVolumeHandling = PLAYBACK_VOLUME_FIXED;
		}

		public void setName(CharSequence name) {
			mNameResId = 0;
			mName = name;
			updated();
		}

		public void setName(int resId) {
			mNameResId = resId;
			mName = null;
			updated();
		}

		public void setDescription(CharSequence description) {
			mDescription = description;
			updated();
		}

		public void setStatus(CharSequence status) {
			mStatus = status;
			updated();
		}

		public void setIconDrawable(Drawable icon) {
			mIcon = icon;
			updated();
		}

		public void setIconResource(int resId) {
			setIconDrawable(android.app.ActivityThread.currentApplication().getDrawable(resId));
		}

		public void setPlaybackType(int type) {
			mPlaybackType = type;
			updated();
		}

		public void setPlaybackStream(int stream) {
			mPlaybackStream = stream;
			updated();
		}

		public void setVolumeHandling(int volumeHandling) {
			mVolumeHandling = volumeHandling;
			updated();
		}

		public void setVolumeMax(int volumeMax) {
			mVolumeMax = volumeMax;
			updated();
		}

		public void setVolume(int volume) {
			volume = Math.max(0, Math.min(volume, getVolumeMax()));
			if (volume == mVolume) return;
			mVolume = volume;
			mCategory.mRouter.changed(this, true);
			if (mGroup != null) mGroup.updateVolume();
		}

		public void setVolumeCallback(VolumeCallback vcb) {
			mVolumeCallback = vcb;
		}

		public void setRemoteControlClient(RemoteControlClient rcc) {
			mRcc = rcc;
		}

		public RemoteControlClient getRemoteControlClient() {
			return mRcc;
		}

		@Override
		public void requestSetVolume(int volume) {
			if (mVolumeHandling == PLAYBACK_VOLUME_VARIABLE && mVolumeCallback != null)
				mVolumeCallback.onVolumeSetRequest(this, volume);
		}

		@Override
		public void requestUpdateVolume(int direction) {
			if (mVolumeHandling == PLAYBACK_VOLUME_VARIABLE && mVolumeCallback != null)
				mVolumeCallback.onVolumeUpdateRequest(this, direction);
		}
	}

	public static class RouteGroup extends RouteInfo {
		final ArrayList<RouteInfo> mRoutes = new ArrayList<>();

		RouteGroup(RouteCategory category) {
			super(category);
			mGroup = this;
			mVolumeHandling = PLAYBACK_VOLUME_FIXED;
			mVolume = 0;
		}

		public int getRouteCount() {
			return mRoutes.size();
		}

		public RouteInfo getRouteAt(int index) {
			return mRoutes.get(index);
		}

		public void addRoute(RouteInfo route) {
			addRoute(route, mRoutes.size());
		}

		public void addRoute(RouteInfo route, int index) {
			if (route.mGroup != null) throw new IllegalStateException("Route is already grouped");
			if (route.mCategory != mCategory) throw new IllegalArgumentException("category");
			MediaRouter router = mCategory.mRouter;
			if (!router.mRoutes.contains(this)) throw new IllegalStateException("Detached group");
			mRoutes.add(index, route);
			route.mGroup = this;
			updateMembers();
			for (CallbackInfo ci : router.mCallbacks)
				if ((ci.types & route.mSupportedTypes) != 0)
					ci.cb.onRouteGrouped(router, route, this, index);
		}

		public void removeRoute(int index) {
			RouteInfo route = mRoutes.remove(index);
			route.mGroup = null;
			MediaRouter router = mCategory.mRouter;
			updateVolume();
			for (CallbackInfo ci : router.mCallbacks)
				if ((ci.types & route.mSupportedTypes) != 0)
					ci.cb.onRouteUngrouped(router, route, this);
			if (mRoutes.isEmpty()) router.removeRoute(this);
			else updateMembers();
		}

		public void removeRoute(RouteInfo route) {
			int index = mRoutes.indexOf(route);
			if (index < 0) throw new IllegalArgumentException("Route is not in this group");
			removeRoute(index);
		}

		private void updateMembers() {
			int types = 0, max = 0;
			boolean fixed = true, local = true;
			for (RouteInfo member : mRoutes) {
				types |= member.mSupportedTypes;
				max = Math.max(max, member.getVolumeMax());
				fixed &= member.getVolumeHandling() == PLAYBACK_VOLUME_FIXED;
				local &= member.getPlaybackType() == PLAYBACK_TYPE_LOCAL;
			}
			mSupportedTypes = types;
			mVolumeMax = max;
			mVolumeHandling = fixed ? PLAYBACK_VOLUME_FIXED : PLAYBACK_VOLUME_VARIABLE;
			mPlaybackType = local ? PLAYBACK_TYPE_LOCAL : PLAYBACK_TYPE_REMOTE;
			mIcon = mRoutes.size() == 1 ? mRoutes.get(0).mIcon : null;
			updateVolume();
			updated();
		}

		private void updateVolume() {
			int highest = 0;
			for (RouteInfo member : mRoutes) highest = Math.max(highest, member.getVolume());
			publishVolume(highest);
		}

		private void publishVolume(int volume) {
			if (mVolume == volume) return;
			mVolume = volume;
			mCategory.mRouter.changed(this, true);
		}

		@Override public CharSequence getName() { return getName(null); }

		@Override public CharSequence getName(Context context) {
			StringBuilder out = new StringBuilder();
			for (RouteInfo member : mRoutes) {
				if (out.length() != 0) out.append(", ");
				out.append(context == null ? member.getName() : member.getName(context));
			}
			return out.toString();
		}

		public void setIconDrawable(Drawable icon) {
			mIcon = icon;
			updated();
		}

		public void setIconResource(int id) {
			setIconDrawable(android.app.ActivityThread.currentApplication().getDrawable(id));
		}

		@Override public void requestSetVolume(int volume) {
			int max = getVolumeMax();
			if (max <= 0) return;
			int level = Math.max(0, Math.min(max, volume));
			// A volume callback can change the group while the request is delivered.
			for (RouteInfo member : new ArrayList<>(mRoutes))
				if (member.mGroup == this) member.requestSetVolume((int)((long)level * member.getVolumeMax() / max));
			if (!mRoutes.isEmpty()) publishVolume(level);
		}

		@Override public void requestUpdateVolume(int direction) {
			for (RouteInfo member : new ArrayList<>(mRoutes))
				if (member.mGroup == this) member.requestUpdateVolume(direction);
			updateVolume();
		}
	}

	/* AOSP MediaRouter.VolumeCallback */
	public static abstract class VolumeCallback {
		public abstract void onVolumeUpdateRequest(RouteInfo info, int direction);
		public abstract void onVolumeSetRequest(RouteInfo info, int volume);
	}

	/* AOSP MediaRouter.Callback */
	public static abstract class Callback {
		public abstract void onRouteSelected(MediaRouter router, int type, RouteInfo info);
		public abstract void onRouteUnselected(MediaRouter router, int type, RouteInfo info);
		public abstract void onRouteAdded(MediaRouter router, RouteInfo info);
		public abstract void onRouteRemoved(MediaRouter router, RouteInfo info);
		public abstract void onRouteChanged(MediaRouter router, RouteInfo info);
		public abstract void onRouteGrouped(MediaRouter router, RouteInfo info, RouteGroup group, int index);
		public abstract void onRouteUngrouped(MediaRouter router, RouteInfo info, RouteGroup group);
		public abstract void onRouteVolumeChanged(MediaRouter router, RouteInfo info);
		public void onRoutePresentationDisplayChanged(MediaRouter router, RouteInfo info) {
		}
	}

	/* AOSP MediaRouter.SimpleCallback */
	public static class SimpleCallback extends Callback {
		@Override
		public void onRouteSelected(MediaRouter router, int type, RouteInfo info) {
		}

		@Override
		public void onRouteUnselected(MediaRouter router, int type, RouteInfo info) {
		}

		@Override
		public void onRouteAdded(MediaRouter router, RouteInfo info) {
		}

		@Override
		public void onRouteRemoved(MediaRouter router, RouteInfo info) {
		}

		@Override
		public void onRouteChanged(MediaRouter router, RouteInfo info) {
		}

		@Override
		public void onRouteGrouped(MediaRouter router, RouteInfo info, RouteGroup group, int index) {
		}

		@Override
		public void onRouteUngrouped(MediaRouter router, RouteInfo info, RouteGroup group) {
		}

		@Override
		public void onRouteVolumeChanged(MediaRouter router, RouteInfo info) {
		}
	}
}
