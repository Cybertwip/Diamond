// SPDX-License-Identifier: GPL-3.0-only
package android.content;

import android.os.Parcel;
import android.os.Parcelable;
import android.util.ArraySet;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Objects;

/** Android 16 option parcel. Providing options alone does not enable a capture service. */
public final class ContentCaptureOptions implements Parcelable {
	public final boolean lite;
	public final int loggingLevel, maxBufferSize, idleFlushingFrequencyMs, textChangeFlushingFrequencyMs, logHistorySize;
	public final boolean disableFlushForViewTreeAppearing, enableReceiver;
	public final ContentProtectionOptions contentProtectionOptions;
	public final ArraySet<ComponentName> whitelistedComponents;

	public ContentCaptureOptions() {
		this(0);
	}

	public ContentCaptureOptions(int loggingLevel) {
		this.lite = true;
		this.loggingLevel = loggingLevel;
		maxBufferSize = idleFlushingFrequencyMs = textChangeFlushingFrequencyMs = logHistorySize = 0;
		disableFlushForViewTreeAppearing = enableReceiver = false;
		contentProtectionOptions = new ContentProtectionOptions(false, 0, Collections.emptyList(), Collections.emptyList(), 0);
		whitelistedComponents = null;
	}

	public ContentCaptureOptions(ArraySet<ComponentName> components) {
		this(2, 500, 5000, 1000, 10, components);
	}

	public ContentCaptureOptions(int logging, int max, int idle, int text, int history, ArraySet<ComponentName> components) {
		this(logging, max, idle, text, history, false, true, new ContentProtectionOptions(), components);
	}

	public ContentCaptureOptions(int logging, int max, int idle, int text, int history,
			boolean disableFlush, boolean receiver, ContentProtectionOptions protection, ArraySet<ComponentName> components) {
		lite = false;
		loggingLevel = logging;
		maxBufferSize = max;
		idleFlushingFrequencyMs = idle;
		textChangeFlushingFrequencyMs = text;
		logHistorySize = history;
		disableFlushForViewTreeAppearing = disableFlush;
		enableReceiver = receiver;
		contentProtectionOptions = Objects.requireNonNull(protection);
		whitelistedComponents = components;
	}

	public static final class ContentProtectionOptions {
		public final boolean enableReceiver;
		public final int bufferSize, optionalGroupsThreshold;
		public final List<List<String>> requiredGroups, optionalGroups;

		public ContentProtectionOptions() {
			this(false, 150, Collections.emptyList(), Collections.emptyList(), 0);
		}

		public ContentProtectionOptions(boolean receiver, int size, List<List<String>> required,
				List<List<String>> optional, int threshold) {
			enableReceiver = receiver;
			bufferSize = size;
			requiredGroups = Objects.requireNonNull(required);
			optionalGroups = Objects.requireNonNull(optional);
			optionalGroupsThreshold = threshold;
		}

		private static List<List<String>> readGroups(Parcel in) {
			int count = in.readInt();
			if (count < 0 || count > in.dataAvail() / 4)
				throw new android.os.BadParcelableException("Invalid content protection group count");
			List<List<String>> groups = new ArrayList<>(count);
			for (int i = 0; i < count; i++) groups.add(in.createStringArrayList());
			return groups;
		}

		private static void writeGroups(Parcel out, List<List<String>> groups) {
			out.writeInt(groups.size());
			for (List<String> group : groups) out.writeStringList(group);
		}

		private void write(Parcel out) {
			out.writeBoolean(enableReceiver);
			out.writeInt(bufferSize);
			writeGroups(out, requiredGroups);
			writeGroups(out, optionalGroups);
			out.writeInt(optionalGroupsThreshold);
		}
	}

	public static final Creator<ContentCaptureOptions> CREATOR = new Creator<ContentCaptureOptions>() {
		@Override @SuppressWarnings("unchecked")
		public ContentCaptureOptions createFromParcel(Parcel in) {
			boolean lite = in.readBoolean();
			int logging = in.readInt();
			if (lite) return new ContentCaptureOptions(logging);
			int max = in.readInt(), idle = in.readInt(), text = in.readInt(), history = in.readInt();
			boolean disableFlush = in.readBoolean(), receiver = in.readBoolean();
			ContentProtectionOptions protection = new ContentProtectionOptions(in.readBoolean(), in.readInt(),
					ContentProtectionOptions.readGroups(in), ContentProtectionOptions.readGroups(in), in.readInt());
			return new ContentCaptureOptions(logging, max, idle, text, history, disableFlush, receiver,
					protection, (ArraySet<ComponentName>)in.readArraySet(null));
		}

		@Override
		public ContentCaptureOptions[] newArray(int size) {
			return new ContentCaptureOptions[size];
		}
	};

	@Override public int describeContents() { return 0; }

	@Override public void writeToParcel(Parcel dest, int flags) {
		dest.writeBoolean(lite);
		dest.writeInt(loggingLevel);
		if (lite) return;
		dest.writeInt(maxBufferSize);
		dest.writeInt(idleFlushingFrequencyMs);
		dest.writeInt(textChangeFlushingFrequencyMs);
		dest.writeInt(logHistorySize);
		dest.writeBoolean(disableFlushForViewTreeAppearing);
		dest.writeBoolean(enableReceiver);
		contentProtectionOptions.write(dest);
		dest.writeArraySet(whitelistedComponents);
	}
}
