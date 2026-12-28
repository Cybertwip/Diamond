package android.service.notification;

import android.app.Service;
import android.content.ComponentName;
import android.content.Intent;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationChannelGroup;
import android.app.NotificationManager;
import android.content.pm.ShortcutInfo;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Parcel;
import android.os.Parcelable;
import android.os.UserHandle;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.CopyOnWriteArrayList;

/* The local notification manager only tracks notifications of the primary app.
 * Binding a service and granting it notification access are separate operations. */
public abstract class NotificationListenerService extends Service {
	public static final String SERVICE_INTERFACE = "android.service.notification.NotificationListenerService";
	public static final int REASON_CLICK = 1;
	public static final int REASON_CANCEL = 2;
	public static final int REASON_CANCEL_ALL = 3;
	public static final int REASON_ERROR = 4;
	public static final int REASON_PACKAGE_CHANGED = 5;
	public static final int REASON_USER_STOPPED = 6;
	public static final int REASON_PACKAGE_BANNED = 7;
	public static final int REASON_APP_CANCEL = 8;
	public static final int REASON_APP_CANCEL_ALL = 9;
	public static final int REASON_LISTENER_CANCEL = 10;
	public static final int REASON_LISTENER_CANCEL_ALL = 11;
	public static final int REASON_GROUP_SUMMARY_CANCELED = 12;
	public static final int REASON_GROUP_OPTIMIZATION = 13;
	public static final int REASON_PACKAGE_SUSPENDED = 14;
	public static final int REASON_PROFILE_TURNED_OFF = 15;
	public static final int REASON_UNAUTOBUNDLED = 16;
	public static final int REASON_CHANNEL_BANNED = 17;
	public static final int REASON_SNOOZED = 18;
	public static final int REASON_TIMEOUT = 19;
	public static final int REASON_CHANNEL_REMOVED = 20;
	public static final int REASON_CLEAR_DATA = 21;
	public static final int REASON_ASSISTANT_CANCEL = 22;
	public static final int REASON_LOCKDOWN = 23;
	public static final int REASON_BUNDLE_DISMISSED = 24;
	public static final int HINT_HOST_DISABLE_EFFECTS = 1;
	public static final int HINT_HOST_DISABLE_NOTIFICATION_EFFECTS = 1 << 1;
	public static final int HINT_HOST_DISABLE_CALL_EFFECTS = 1 << 2;
	public static final int INTERRUPTION_FILTER_ALL = 1;
	public static final int INTERRUPTION_FILTER_PRIORITY = 2;
	public static final int INTERRUPTION_FILTER_NONE = 3;
	public static final int INTERRUPTION_FILTER_ALARMS = 4;
	public static final int INTERRUPTION_FILTER_UNKNOWN = 0;
	public static final int FLAG_FILTER_TYPE_CONVERSATIONS = 1;
	public static final int FLAG_FILTER_TYPE_ALERTING = 2;
	public static final int FLAG_FILTER_TYPE_SILENT = 4;
	public static final int FLAG_FILTER_TYPE_ONGOING = 8;
	public static final int TRIM_FULL = 0;
	public static final int TRIM_LIGHT = 1;
	public static final int NOTIFICATION_CHANNEL_OR_GROUP_ADDED = 1;
	public static final int NOTIFICATION_CHANNEL_OR_GROUP_UPDATED = 2;
	public static final int NOTIFICATION_CHANNEL_OR_GROUP_DELETED = 3;
	public static final String META_DATA_DISABLED_FILTER_TYPES = "android.service.notification.disabled_filter_types";
	public static final String META_DATA_DEFAULT_AUTOBIND = "android.service.notification.default_autobind_listenerservice";
	public static final String ACTION_SETTINGS_HOME = "android.service.notification.action.SETTINGS_HOME";
	@Deprecated
	public static final int SUPPRESSED_EFFECT_SCREEN_OFF = NotificationManager.Policy.SUPPRESSED_EFFECT_SCREEN_OFF;
	@Deprecated
	public static final int SUPPRESSED_EFFECT_SCREEN_ON = NotificationManager.Policy.SUPPRESSED_EFFECT_SCREEN_ON;
	public static final String META_DATA_DEFAULT_FILTER_TYPES = "android.service.notification.default_filter_types";

	/* AOSP NotificationListenerService.RankingMap: the rankings of the active notifications */
	public static class RankingMap implements Parcelable {
		private ArrayList<String> mOrderedKeys = new ArrayList<>();
		private HashMap<String, Ranking> mRankings = new HashMap<>();

		public RankingMap(Ranking[] rankings) {
			for (int i = 0; i < rankings.length; i++) {
				final String key = rankings[i].getKey();
				mOrderedKeys.add(key);
				mRankings.put(key, rankings[i]);
			}
		}

		private RankingMap(Parcel in) {
			final int count = in.readInt();
			mOrderedKeys.ensureCapacity(count);
			for (int i = 0; i < count; i++) {
				final Ranking r = new Ranking(in);
				final String key = r.getKey();
				mOrderedKeys.add(key);
				mRankings.put(key, r);
			}
		}

		@Override
		public boolean equals(Object o) {
			if (this == o) return true;
			if (o == null || getClass() != o.getClass()) return false;
			RankingMap other = (RankingMap)o;
			return mOrderedKeys.equals(other.mOrderedKeys) && mRankings.equals(other.mRankings);
		}

		@Override
		public int describeContents() {
			return 0;
		}

		@Override
		public void writeToParcel(Parcel out, int flags) {
			final int count = mOrderedKeys.size();
			out.writeInt(count);
			for (int i = 0; i < count; i++) {
				mRankings.get(mOrderedKeys.get(i)).writeToParcel(out, flags);
			}
		}

		public static final Creator<RankingMap> CREATOR = new Creator<RankingMap>() {
			@Override
			public RankingMap createFromParcel(Parcel source) {
				return new RankingMap(source);
			}

			@Override
			public RankingMap[] newArray(int size) {
				return new RankingMap[size];
			}
		};

		public String[] getOrderedKeys() {
			return mOrderedKeys.toArray(new String[0]);
		}

		public boolean getRanking(String key, Ranking outRanking) {
			if (mRankings.containsKey(key)) {
				outRanking.populate(mRankings.get(key));
				return true;
			}
			return false;
		}

		public Ranking getRawRankingObject(String key) {
			return mRankings.get(key);
		}
	}

	/* AOSP NotificationListenerService.Ranking: the ranking of one notification, filled by populate() */
	public static class Ranking {
		public static final int VISIBILITY_NO_OVERRIDE = -1000;

		public static final int USER_SENTIMENT_NEGATIVE = -1;
		public static final int USER_SENTIMENT_NEUTRAL = 0;
		public static final int USER_SENTIMENT_POSITIVE = 1;

		public static final int RANKING_DEMOTED = -1;
		public static final int RANKING_UNCHANGED = 0;
		public static final int RANKING_PROMOTED = 1;

		private String mKey;
		private int mRank = -1;
		private boolean mIsAmbient;
		private boolean mMatchesInterruptionFilter;
		private int mVisibilityOverride;
		private int mSuppressedVisualEffects;
		private int mImportance;
		private CharSequence mImportanceExplanation;
		private float mRankingScore;
		private String mOverrideGroupKey;
		private NotificationChannel mChannel;
		private ArrayList<String> mOverridePeople;
		private ArrayList<SnoozeCriterion> mSnoozeCriteria;
		private boolean mShowBadge;
		private int mUserSentiment = USER_SENTIMENT_NEUTRAL;
		private boolean mHidden;
		private long mLastAudiblyAlertedMs;
		private boolean mNoisy;
		private ArrayList<Notification.Action> mSmartActions;
		private ArrayList<CharSequence> mSmartReplies;
		private boolean mCanBubble;
		private boolean mIsTextChanged;
		private boolean mIsConversation;
		private ShortcutInfo mShortcutInfo;
		private int mRankingAdjustment;
		private boolean mIsBubble;
		private int mProposedImportance;
		private boolean mSensitiveContent;
		private String mSummarization;

		private static final int PARCEL_VERSION = 2;

		public Ranking() {}

		/* AOSP Ranking.writeToParcel (a Ranking can be parceled but is not Parcelable); the char sequence list is
		 * the length (-1 for null) and the elements, as Parcel.writeCharSequenceList */
		public void writeToParcel(Parcel out, int flags) {
			out.writeInt(PARCEL_VERSION);
			out.writeString(mKey);
			out.writeInt(mRank);
			out.writeBoolean(mIsAmbient);
			out.writeBoolean(mMatchesInterruptionFilter);
			out.writeInt(mVisibilityOverride);
			out.writeInt(mSuppressedVisualEffects);
			out.writeInt(mImportance);
			out.writeCharSequence(mImportanceExplanation);
			out.writeFloat(mRankingScore);
			out.writeString(mOverrideGroupKey);
			out.writeParcelable(mChannel, flags);
			out.writeStringList(mOverridePeople);
			out.writeTypedList(mSnoozeCriteria);
			out.writeBoolean(mShowBadge);
			out.writeInt(mUserSentiment);
			out.writeBoolean(mHidden);
			out.writeLong(mLastAudiblyAlertedMs);
			out.writeBoolean(mNoisy);
			out.writeTypedList(mSmartActions);
			if (mSmartReplies == null) {
				out.writeInt(-1);
			} else {
				out.writeInt(mSmartReplies.size());
				for (CharSequence cs : mSmartReplies) {
					out.writeCharSequence(cs);
				}
			}
			out.writeBoolean(mCanBubble);
			out.writeBoolean(mIsTextChanged);
			out.writeBoolean(mIsConversation);
			out.writeParcelable(mShortcutInfo, flags);
			out.writeInt(mRankingAdjustment);
			out.writeBoolean(mIsBubble);
			out.writeInt(mProposedImportance);
			out.writeBoolean(mSensitiveContent);
			out.writeString(mSummarization);
		}

		public Ranking(Parcel in) {
			final ClassLoader cl = getClass().getClassLoader();

			final int version = in.readInt();
			if (version != PARCEL_VERSION) {
				throw new IllegalArgumentException("malformed Ranking parcel: " + in + " version "
						+ version + ", expected " + PARCEL_VERSION);
			}
			mKey = in.readString();
			mRank = in.readInt();
			mIsAmbient = in.readBoolean();
			mMatchesInterruptionFilter = in.readBoolean();
			mVisibilityOverride = in.readInt();
			mSuppressedVisualEffects = in.readInt();
			mImportance = in.readInt();
			mImportanceExplanation = in.readCharSequence();
			mRankingScore = in.readFloat();
			mOverrideGroupKey = in.readString();
			mChannel = in.readParcelable(cl, NotificationChannel.class);
			mOverridePeople = in.createStringArrayList();
			mSnoozeCriteria = in.createTypedArrayList(SnoozeCriterion.CREATOR);
			mShowBadge = in.readBoolean();
			mUserSentiment = in.readInt();
			mHidden = in.readBoolean();
			mLastAudiblyAlertedMs = in.readLong();
			mNoisy = in.readBoolean();
			mSmartActions = in.createTypedArrayList(Notification.Action.CREATOR);
			final int replies = in.readInt();
			if (replies < 0) {
				mSmartReplies = null;
			} else {
				mSmartReplies = new ArrayList<>(replies);
				for (int i = 0; i < replies; i++) {
					mSmartReplies.add(in.readCharSequence());
				}
			}
			mCanBubble = in.readBoolean();
			mIsTextChanged = in.readBoolean();
			mIsConversation = in.readBoolean();
			mShortcutInfo = in.readParcelable(cl, ShortcutInfo.class);
			mRankingAdjustment = in.readInt();
			mIsBubble = in.readBoolean();
			mProposedImportance = in.readInt();
			mSensitiveContent = in.readBoolean();
			mSummarization = in.readString();
		}

		public String getKey() {
			return mKey;
		}

		public int getRank() {
			return mRank;
		}

		public boolean isAmbient() {
			return mIsAmbient;
		}

		public int getLockscreenVisibilityOverride() {
			return mVisibilityOverride;
		}

		public int getSuppressedVisualEffects() {
			return mSuppressedVisualEffects;
		}

		public boolean matchesInterruptionFilter() {
			return mMatchesInterruptionFilter;
		}

		public int getImportance() {
			return mImportance;
		}

		public CharSequence getImportanceExplanation() {
			return mImportanceExplanation;
		}

		public float getRankingScore() {
			return mRankingScore;
		}

		public int getProposedImportance() {
			return mProposedImportance;
		}

		public boolean hasSensitiveContent() {
			return mSensitiveContent;
		}

		public String getOverrideGroupKey() {
			return mOverrideGroupKey;
		}

		public NotificationChannel getChannel() {
			return mChannel;
		}

		public int getUserSentiment() {
			return mUserSentiment;
		}

		public List<String> getAdditionalPeople() {
			return mOverridePeople;
		}

		public List<SnoozeCriterion> getSnoozeCriteria() {
			return mSnoozeCriteria;
		}

		public List<Notification.Action> getSmartActions() {
			return mSmartActions == null ? Collections.emptyList() : mSmartActions;
		}

		public void setSmartActions(ArrayList<Notification.Action> smartActions) {
			mSmartActions = smartActions;
		}

		public List<CharSequence> getSmartReplies() {
			return mSmartReplies == null ? Collections.emptyList() : mSmartReplies;
		}

		public boolean canShowBadge() {
			return mShowBadge;
		}

		public boolean isSuspended() {
			return mHidden;
		}

		public long getLastAudiblyAlertedMillis() {
			return mLastAudiblyAlertedMs;
		}

		public boolean canBubble() {
			return mCanBubble;
		}

		public boolean isTextChanged() {
			return mIsTextChanged;
		}

		public boolean isNoisy() {
			return mNoisy;
		}

		public boolean isConversation() {
			return mIsConversation;
		}

		public boolean isBubble() {
			return mIsBubble;
		}

		public ShortcutInfo getConversationShortcutInfo() {
			return mShortcutInfo;
		}

		public String getSummarization() {
			return mSummarization;
		}

		public int getRankingAdjustment() {
			return mRankingAdjustment;
		}

		public void populate(String key, int rank, boolean matchesInterruptionFilter,
		                     int visibilityOverride, int suppressedVisualEffects, int importance,
		                     CharSequence explanation, String overrideGroupKey,
		                     NotificationChannel channel, ArrayList<String> overridePeople,
		                     ArrayList<SnoozeCriterion> snoozeCriteria, boolean showBadge,
		                     int userSentiment, boolean hidden, long lastAudiblyAlertedMs,
		                     boolean noisy, ArrayList<Notification.Action> smartActions,
		                     ArrayList<CharSequence> smartReplies, boolean canBubble,
		                     boolean isTextChanged, boolean isConversation, ShortcutInfo shortcutInfo,
		                     int rankingAdjustment, boolean isBubble, int proposedImportance,
		                     boolean sensitiveContent, String summarization) {
			mKey = key;
			mRank = rank;
			mIsAmbient = importance < NotificationManager.IMPORTANCE_LOW;
			mMatchesInterruptionFilter = matchesInterruptionFilter;
			mVisibilityOverride = visibilityOverride;
			mSuppressedVisualEffects = suppressedVisualEffects;
			mImportance = importance;
			mImportanceExplanation = explanation;
			mOverrideGroupKey = overrideGroupKey;
			mChannel = channel;
			mOverridePeople = overridePeople;
			mSnoozeCriteria = snoozeCriteria;
			mShowBadge = showBadge;
			mUserSentiment = userSentiment;
			mHidden = hidden;
			mLastAudiblyAlertedMs = lastAudiblyAlertedMs;
			mNoisy = noisy;
			mSmartActions = smartActions;
			mSmartReplies = smartReplies;
			mCanBubble = canBubble;
			mIsTextChanged = isTextChanged;
			mIsConversation = isConversation;
			mShortcutInfo = shortcutInfo;
			mRankingAdjustment = rankingAdjustment;
			mIsBubble = isBubble;
			mProposedImportance = proposedImportance;
			mSensitiveContent = sensitiveContent;
			mSummarization = (summarization == null || summarization.isEmpty()) ? null : summarization;
		}

		public Ranking withAudiblyAlertedInfo(Ranking previous) {
			if (previous != null && previous.mLastAudiblyAlertedMs > 0 && this.mLastAudiblyAlertedMs <= 0) {
				this.mLastAudiblyAlertedMs = previous.mLastAudiblyAlertedMs;
			}
			return this;
		}

		public void populate(Ranking other) {
			populate(other.mKey, other.mRank, other.mMatchesInterruptionFilter, other.mVisibilityOverride,
			         other.mSuppressedVisualEffects, other.mImportance, other.mImportanceExplanation,
			         other.mOverrideGroupKey, other.mChannel, other.mOverridePeople, other.mSnoozeCriteria,
			         other.mShowBadge, other.mUserSentiment, other.mHidden, other.mLastAudiblyAlertedMs,
			         other.mNoisy, other.mSmartActions, other.mSmartReplies, other.mCanBubble,
			         other.mIsTextChanged, other.mIsConversation, other.mShortcutInfo,
			         other.mRankingAdjustment, other.mIsBubble, other.mProposedImportance,
			         other.mSensitiveContent, other.mSummarization);
		}

		public static String importanceToString(int importance) {
			switch (importance) {
			case NotificationManager.IMPORTANCE_UNSPECIFIED:
				return "UNSPECIFIED";
			case NotificationManager.IMPORTANCE_NONE:
				return "NONE";
			case NotificationManager.IMPORTANCE_MIN:
				return "MIN";
			case NotificationManager.IMPORTANCE_LOW:
				return "LOW";
			case NotificationManager.IMPORTANCE_DEFAULT:
				return "DEFAULT";
			case NotificationManager.IMPORTANCE_HIGH:
			case NotificationManager.IMPORTANCE_MAX:
				return "HIGH";
			default:
				return "UNKNOWN(" + String.valueOf(importance) + ")";
			}
		}

		@Override
		public boolean equals(Object o) {
			if (this == o) return true;
			if (o == null || getClass() != o.getClass()) return false;
			Ranking other = (Ranking)o;
			return Objects.equals(mKey, other.mKey)
			       && Objects.equals(mRank, other.mRank)
			       && Objects.equals(mMatchesInterruptionFilter, other.mMatchesInterruptionFilter)
			       && Objects.equals(mVisibilityOverride, other.mVisibilityOverride)
			       && Objects.equals(mSuppressedVisualEffects, other.mSuppressedVisualEffects)
			       && Objects.equals(mImportance, other.mImportance)
			       && Objects.equals(mImportanceExplanation, other.mImportanceExplanation)
			       && Objects.equals(mOverrideGroupKey, other.mOverrideGroupKey)
			       && Objects.equals(mChannel, other.mChannel)
			       && Objects.equals(mOverridePeople, other.mOverridePeople)
			       && Objects.equals(mSnoozeCriteria, other.mSnoozeCriteria)
			       && Objects.equals(mShowBadge, other.mShowBadge)
			       && Objects.equals(mUserSentiment, other.mUserSentiment)
			       && Objects.equals(mHidden, other.mHidden)
			       && Objects.equals(mLastAudiblyAlertedMs, other.mLastAudiblyAlertedMs)
			       && Objects.equals(mNoisy, other.mNoisy)
			       /* Action has no equals(), as in AOSP only the list lengths are compared */
			       && ((mSmartActions == null ? 0 : mSmartActions.size())
			           == (other.mSmartActions == null ? 0 : other.mSmartActions.size()))
			       && Objects.equals(mSmartReplies, other.mSmartReplies)
			       && Objects.equals(mCanBubble, other.mCanBubble)
			       && Objects.equals(mIsTextChanged, other.mIsTextChanged)
			       && Objects.equals(mIsConversation, other.mIsConversation)
			       && Objects.equals((mShortcutInfo == null ? 0 : mShortcutInfo.getId()),
			                         (other.mShortcutInfo == null ? 0 : other.mShortcutInfo.getId()))
			       && Objects.equals(mRankingAdjustment, other.mRankingAdjustment)
			       && Objects.equals(mIsBubble, other.mIsBubble)
			       && Objects.equals(mProposedImportance, other.mProposedImportance)
			       && Objects.equals(mSensitiveContent, other.mSensitiveContent)
			       && Objects.equals(mSummarization, other.mSummarization);
		}
	}

	public void onNotificationPosted(StatusBarNotification sbn) {
		// optional
	}

	public void onNotificationPosted(StatusBarNotification sbn, RankingMap rankingMap) {
		onNotificationPosted(sbn);
	}

	public void onNotificationRemoved(StatusBarNotification sbn) {
		// optional
	}

	public void onNotificationRemoved(StatusBarNotification sbn, RankingMap rankingMap) {
		onNotificationRemoved(sbn);
	}

	public void onNotificationRemoved(StatusBarNotification sbn, RankingMap rankingMap, int reason) {
		onNotificationRemoved(sbn, rankingMap);
	}

	public void onListenerConnected() {
		// optional
	}

	public void onListenerDisconnected() {
		// optional
	}

	public void onNotificationRankingUpdate(RankingMap rankingMap) {
		// optional
	}

	public void onSilentStatusBarIconsVisibilityChanged(boolean hideSilentStatusIcons) {
		// optional
	}

	public void onNotificationChannelModified(String pkg, UserHandle user, NotificationChannel channel,
	                                          int modificationType) {
		// optional
	}

	public void onNotificationChannelGroupModified(String pkg, UserHandle user, NotificationChannelGroup group,
	                                               int modificationType) {
		// optional
	}

	/* Channel administration additionally requires a companion device association
	 * or notification assistant role. Neither is provided by listener access. */
	private void checkChannelAccess() {
		if (atlApproved()) throw new SecurityException("android.permission.MANAGE_NOTIFICATIONS");
	}

	public final NotificationChannel createConversationNotificationChannelForPackage(String pkg, UserHandle user,
	                                                                                 String parentChannelId,
	                                                                                 String conversationId) {
		checkChannelAccess();
		return null;
	}

	public final List<NotificationChannelGroup> getNotificationChannelGroups(String pkg, UserHandle user) {
		checkChannelAccess();
		return null;
	}

	public final List<NotificationChannel> getNotificationChannels(String pkg, UserHandle user) {
		checkChannelAccess();
		return null;
	}

	public final void updateNotificationChannel(String pkg, UserHandle user, NotificationChannel channel) {
		checkChannelAccess();
	}

	public final void migrateNotificationFilter(int defaultTypes, List<String> disallowedPkgs) {
		if (!atlApproved()) return;
		Filter filter = this.filter;
		if (filter != null && filter.migrate(defaultTypes, disallowedPkgs)) {
			StatusBarNotification[] snapshot = manager.getActiveNotifications();
			dispatch(null, 0, snapshot);
		}
	}

	public void onListenerHintsChanged(int hints) {
		// optional
	}

	public void onInterruptionFilterChanged(int interruptionFilter) {
		// optional
	}

	/* A single visibility decision governs enumeration, commands, callbacks and rankings. */
	static final class Filter {
		final String pkg;
		final UserHandle user;
		private final int disabled;
		private final boolean manifestTypes;
		private boolean migrated;
		private volatile int types;

		Filter(String pkg, UserHandle user, Bundle metadata) {
			this.pkg = pkg;
			this.user = user;
			manifestTypes = metadata != null && metadata.containsKey(META_DATA_DEFAULT_FILTER_TYPES);
			disabled = metadata == null ? 0 : parseTypes(metadata.get(META_DATA_DISABLED_FILTER_TYPES));
			types = (manifestTypes ? parseTypes(metadata.get(META_DATA_DEFAULT_FILTER_TYPES)) : 15) & ~disabled;
		}

		static int parseTypes(Object value) {
			if (value == null) return 0;
			int result = 0;
			for (String part : value.toString().split("[|,]")) {
				switch (part.trim()) {
				case "ongoing": result |= FLAG_FILTER_TYPE_ONGOING; break;
				case "conversations": result |= FLAG_FILTER_TYPE_CONVERSATIONS; break;
				case "alerting": result |= FLAG_FILTER_TYPE_ALERTING; break;
				case "silent": result |= FLAG_FILTER_TYPE_SILENT; break;
				default:
					try { result |= Integer.parseInt(part.trim()); }
					catch (NumberFormatException ignored) {}
				}
			}
			return result;
		}

		synchronized boolean migrate(int defaults, List<String> excluded) {
			if (migrated) return false;
			migrated = true;
			if (excluded != null && excluded.contains(pkg)) types = 0;
			else if (!manifestTypes) types = defaults & ~disabled;
			return true;
		}

		boolean accepts(StatusBarNotification item) {
			if (!pkg.equals(item.getPackageName()) || !user.equals(item.getUser())) return false;
			Notification n = item.getNotification();
			int importance = NotificationManager.atlImportance(n);
			int type;
			if (item.isOngoing() && importance > NotificationManager.IMPORTANCE_MIN)
				type = FLAG_FILTER_TYPE_ONGOING;
			else if (Notification.CATEGORY_MESSAGE.equals(n.category) && n.getShortcutId() != null)
				type = FLAG_FILTER_TYPE_CONVERSATIONS;
			else type = importance >= NotificationManager.IMPORTANCE_DEFAULT ?
			    FLAG_FILTER_TYPE_ALERTING : FLAG_FILTER_TYPE_SILENT;
			return (types & type) != 0;
		}

		StatusBarNotification[] select(StatusBarNotification[] items, String[] keys, int trim) {
			ArrayList<StatusBarNotification> result = new ArrayList<>();
			if (keys == null) {
				for (StatusBarNotification item : items)
					if (accepts(item)) result.add(copy(item, trim));
			} else {
				HashMap<String, StatusBarNotification> index = new HashMap<>();
				for (StatusBarNotification item : items)
					if (accepts(item)) index.put(item.getKey(), item);
				for (String key : keys) {
					StatusBarNotification item = index.get(key);
					if (item != null) result.add(copy(item, trim));
				}
			}
			return result.toArray(new StatusBarNotification[0]);
		}

		RankingMap ranking(StatusBarNotification[] items, int interruptionFilter, int hints) {
			ArrayList<Ranking> rankings = new ArrayList<>();
			for (StatusBarNotification item : items) {
				if (!accepts(item)) continue;
				Notification n = item.getNotification();
				NotificationChannel channel = manager.getNotificationChannel(n.getChannelId());
				Ranking r = new Ranking();
				r.mKey = item.getKey();
				r.mChannel = channel;
				r.mImportance = NotificationManager.atlImportance(n);
				r.mProposedImportance = NotificationManager.IMPORTANCE_UNSPECIFIED;
				r.mIsAmbient = r.mImportance < NotificationManager.IMPORTANCE_LOW;
				r.mVisibilityOverride = Ranking.VISIBILITY_NO_OVERRIDE;
				r.mOverrideGroupKey = item.getOverrideGroupKey();
				r.mShowBadge = channel == null || channel.canShowBadge();
				r.mIsConversation = (channel != null && channel.isConversation() && !channel.isDemoted())
				    || (Notification.CATEGORY_MESSAGE.equals(n.category) && n.getShortcutId() != null);
				r.mMatchesInterruptionFilter = interruptionFilter == INTERRUPTION_FILTER_ALL ||
				    (interruptionFilter == INTERRUPTION_FILTER_ALARMS && Notification.CATEGORY_ALARM.equals(n.category)) ||
				    (interruptionFilter == INTERRUPTION_FILTER_PRIORITY && channel != null && channel.canBypassDnd());
				if (!r.mMatchesInterruptionFilter)
					r.mSuppressedVisualEffects = manager.getConsolidatedNotificationPolicy().suppressedVisualEffects;
				int suppress = HINT_HOST_DISABLE_EFFECTS | (Notification.CATEGORY_CALL.equals(n.category)
				    ? HINT_HOST_DISABLE_CALL_EFFECTS : HINT_HOST_DISABLE_NOTIFICATION_EFFECTS);
				boolean noisy = channel == null ? n.sound != null || n.vibrate != null ||
				    (n.defaults & (Notification.DEFAULT_SOUND | Notification.DEFAULT_VIBRATE)) != 0
				    : channel.getSound() != null || channel.shouldVibrate();
				r.mNoisy = noisy && r.mMatchesInterruptionFilter && (hints & suppress) == 0
				    && r.mImportance >= NotificationManager.IMPORTANCE_DEFAULT;
				rankings.add(r);
			}
			// posted is insertion ordered and moves updates to the end. Within
			// an importance level the newest notification ranks first.
			Collections.reverse(rankings);
			Collections.sort(rankings, (a, b) -> Integer.compare(b.mImportance, a.mImportance));
			for (int i = 0; i < rankings.size(); i++) rankings.get(i).mRank = i;
			return new RankingMap(rankings.toArray(new Ranking[0]));
		}
	}

	private static StatusBarNotification copy(StatusBarNotification item, int trim) {
		return trim == TRIM_LIGHT ? item.cloneLight() : item.clone();
	}

	private static final NotificationManager manager = new NotificationManager();
	private static final CopyOnWriteArrayList<NotificationListenerService> listeners = new CopyOnWriteArrayList<>();
	private NotificationBinding.Endpoint endpoint;
	private volatile NotificationBinding binding;
	private volatile boolean connected;
	private volatile Filter filter;
	private volatile RankingMap ranking;
	private volatile int hints;
	private volatile int trim;
	private int lastFilter;
	private Handler handler;

	/** @hide Never authorize from isBound(), which apps can override. */
	public final boolean atlApproved() {
		NotificationBinding current = binding;
		if (!connected || current == null) return false;
		if (current.approved()) return true;
		current.close();
		return false;
	}

	/** @hide Apply the same filter to commands as to callbacks. */
	public final boolean atlVisible(StatusBarNotification item) {
		Filter current = filter;
		return connected && current != null && current.accepts(item);
	}

	/** @hide Called under the post lock. No app callbacks or copies unless there is a listener. */
	public static void atlChanged(StatusBarNotification item, int reason) {
		if (listeners.isEmpty()) return;
		StatusBarNotification[] snapshot = manager.getActiveNotifications();
		for (NotificationListenerService service : listeners)
			service.dispatch(item, reason, snapshot);
	}

	private void dispatch(StatusBarNotification item, int reason, StatusBarNotification[] snapshot) {
		NotificationBinding current = binding;
		if (current == null || !connected) return;
		handler.post(() -> {
			if (binding != current || !atlApproved()) return;
			if (item != null && !filter.accepts(item)) return;
			int interruptionFilter = manager.getCurrentInterruptionFilter();
			RankingMap next = filter.ranking(snapshot, interruptionFilter, combinedHints());
			ranking = next;
			if (lastFilter != interruptionFilter) {
				lastFilter = interruptionFilter;
				onInterruptionFilterChanged(interruptionFilter);
				if (binding != current || !connected) return;
			}
			deliver(item, reason, trim, next);
		});
	}

	final void deliver(StatusBarNotification item, int reason, int trim, RankingMap next) {
		if (item == null) onNotificationRankingUpdate(next);
		else if (reason == 0) onNotificationPosted(copy(item, trim), next);
		else onNotificationRemoved(item.cloneLight(), next, reason);
	}

	void connected(NotificationBinding connection) {
		Bundle metadata;
		try {
			metadata = getPackageManager().getServiceInfo(connection.component, PackageManager.GET_META_DATA).metaData;
		} catch (PackageManager.NameNotFoundException removed) {
			connection.close();
			return;
		}
		handler = new Handler(Looper.getMainLooper());
		filter = new Filter(connection.component.getPackageName(), android.os.Process.myUserHandle(), metadata);
		binding = connection;
		lastFilter = manager.getCurrentInterruptionFilter();
		trim = TRIM_FULL;
		ranking = filter.ranking(manager.getActiveNotifications(), lastFilter, combinedHints());
		connected = true;
		listeners.add(this);
		onListenerConnected();
	}

	void disconnected(NotificationBinding connection) {
		if (binding != connection) return;
		int old = combinedHints();
		listeners.remove(this);
		connected = false;
		binding = null;
		handler.removeCallbacksAndMessages(null);
		filter = null;
		ranking = null;
		hints = 0;
		publishHints(old);
		onListenerDisconnected();
	}

	@Deprecated
	public final void cancelNotification(String pkg, String tag, int id) {
		if (!atlApproved() || getApplicationInfo().targetSdkVersion >= android.os.Build.VERSION_CODES.LOLLIPOP) return;
		for (StatusBarNotification item : manager.getActiveNotifications())
			if (item.getId() == id && item.getPackageName().equals(pkg) && Objects.equals(item.getTag(), tag))
				cancelNotification(item.getKey());
	}

	public final void cancelNotification(String key) {
		cancelNotifications(new String[] { key });
	}

	public final void cancelAllNotifications() {
		cancelNotifications(null);
	}

	public final void cancelNotifications(String[] keys) {
		manager.atlListenerAction(this, keys, keys == null ? REASON_LISTENER_CANCEL_ALL : REASON_LISTENER_CANCEL, 0);
	}

	public final void snoozeNotification(String key, long durationMs) {
		if (durationMs > 0) manager.atlListenerAction(this, new String[] { key }, REASON_SNOOZED, durationMs);
	}

	public final void setNotificationsShown(String[] keys) {
		if (keys != null) manager.atlListenerAction(this, keys, 0, 0);
	}

	public final void setOnNotificationPostedTrim(int trim) {
		if (atlApproved()) this.trim = trim;
	}

	public StatusBarNotification[] getActiveNotifications() {
		return getActiveNotifications(null, TRIM_FULL);
	}

	public StatusBarNotification[] getActiveNotifications(String[] keys) {
		return getActiveNotifications(keys, TRIM_FULL);
	}

	public StatusBarNotification[] getActiveNotifications(int trim) {
		return getActiveNotifications(null, trim);
	}

	public StatusBarNotification[] getActiveNotifications(String[] keys, int trim) {
		Filter current = filter;
		if (current == null || !atlApproved()) return null;
		return current.select(manager.getActiveNotifications(), keys, trim);
	}

	public final StatusBarNotification[] getSnoozedNotifications() {
		return manager.atlSnoozed(this);
	}

	private static int combinedHints() {
		int result = 0;
		for (NotificationListenerService service : listeners) result |= service.hints;
		return result;
	}

	private static void publishHints(int previous) {
		int current = combinedHints();
		if (current == previous) return;
		StatusBarNotification[] snapshot = manager.getActiveNotifications();
		for (NotificationListenerService service : listeners) {
			NotificationBinding binding = service.binding;
			service.handler.post(() -> {
				if (binding == service.binding && service.atlApproved()) service.onListenerHintsChanged(current);
			});
			service.dispatch(null, 0, snapshot);
		}
	}

	public final int getCurrentListenerHints() {
		return atlApproved() ? combinedHints() : 0;
	}

	public final int getCurrentInterruptionFilter() {
		return atlApproved() ? manager.getCurrentInterruptionFilter() : INTERRUPTION_FILTER_UNKNOWN;
	}

	public final void clearRequestedListenerHints() {
		requestListenerHints(0);
	}

	public final void requestListenerHints(int requested) {
		if (!atlApproved()) return;
		int previous = combinedHints();
		hints = requested & (HINT_HOST_DISABLE_EFFECTS | HINT_HOST_DISABLE_NOTIFICATION_EFFECTS |
		                     HINT_HOST_DISABLE_CALL_EFFECTS);
		publishHints(previous);
	}

	public final void requestInterruptionFilter(int interruptionFilter) {
		if (!atlApproved()) return;
		manager.setInterruptionFilter(interruptionFilter);
	}

	public RankingMap getCurrentRanking() {
		return atlApproved() ? ranking : null;
	}

	@Override
	public synchronized IBinder onBind(Intent intent) {
		if (endpoint == null)
			endpoint = new NotificationBinding.Endpoint(this, "android.service.notification.INotificationListener");
		return endpoint;
	}

	protected synchronized boolean isBound() {
		return endpoint != null;
	}

	public static void requestRebind(ComponentName componentName) {
		NotificationBinding.rebind(componentName, true);
	}

	public static void requestUnbind(ComponentName componentName) {
		NotificationBinding.unbindListener(componentName);
	}

	public final void requestUnbind() {
		NotificationBinding current = binding;
		if (current == null) return;
		connected = false;
		current.close();
	}

	@Override
	public void onDestroy() {
		requestUnbind();
		synchronized (this) { endpoint = null; }
		super.onDestroy();
	}
}
