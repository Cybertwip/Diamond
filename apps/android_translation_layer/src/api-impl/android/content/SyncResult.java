package android.content;

public final class SyncResult implements android.os.Parcelable {
	public static final SyncResult ALREADY_IN_PROGRESS = new SyncResult(true);
	public final SyncStats stats;

	public SyncResult() {
		this(false);
	}

	private SyncResult(boolean busy) {
		syncAlreadyInProgress = busy;
		stats = new SyncStats();
	}
	public final boolean syncAlreadyInProgress;
	public boolean tooManyDeletions;
	public boolean tooManyRetries;
	public boolean databaseError;
	public boolean fullSyncRequested;
	public boolean partialSyncUnavailable;
	public boolean moreRecordsToGet;
	public long delayUntil;

	public boolean hasHardError() {
		return stats.numParseExceptions > 0 || stats.numConflictDetectedExceptions > 0 || stats.numAuthExceptions > 0
		    || tooManyDeletions || tooManyRetries || databaseError;
	}

	public boolean hasSoftError() {
		return syncAlreadyInProgress || stats.numIoExceptions > 0;
	}

	public boolean hasError() {
		return hasSoftError() || hasHardError();
	}

	public boolean madeSomeProgress() {
		return stats.numInserts > 0 || stats.numUpdates > 0 || (stats.numDeletes > 0 && !tooManyDeletions);
	}

	public void clear() {
		if (syncAlreadyInProgress)
			throw new UnsupportedOperationException("Cannot reset an in-progress sync result");
		stats.clear();
		tooManyDeletions = tooManyRetries = databaseError = false;
		fullSyncRequested = partialSyncUnavailable = moreRecordsToGet = false;
		delayUntil = 0;
	}

	public String toDebugString() {
		StringBuilder status = new StringBuilder();
		if (fullSyncRequested) status.append("f1");
		if (partialSyncUnavailable) status.append("r1");
		if (hasHardError()) status.append("X1");
		if (stats.numParseExceptions > 0) status.append('e').append(stats.numParseExceptions);
		if (stats.numConflictDetectedExceptions > 0) status.append('c').append(stats.numConflictDetectedExceptions);
		if (stats.numAuthExceptions > 0) status.append('a').append(stats.numAuthExceptions);
		if (tooManyDeletions) status.append("D1");
		if (tooManyRetries) status.append("R1");
		if (databaseError) status.append("b1");
		if (hasSoftError()) status.append("x1");
		if (syncAlreadyInProgress) status.append("l1");
		if (stats.numIoExceptions > 0) status.append('I').append(stats.numIoExceptions);
		return status.toString();
	}

	@Override
	public String toString() {
		return "SyncResult{" + stats + ", tooManyDeletions=" + tooManyDeletions + ", tooManyRetries=" + tooManyRetries
		     + ", databaseError=" + databaseError + ", fullSyncRequested=" + fullSyncRequested
		     + ", moreRecordsToGet=" + moreRecordsToGet + ", delayUntil=" + delayUntil + "}";
	}

	/* AOSP SyncResult(Parcel)/writeToParcel()/describeContents()/CREATOR */
	private SyncResult(android.os.Parcel parcel) {
		syncAlreadyInProgress = parcel.readInt() != 0;
		tooManyDeletions = parcel.readInt() != 0;
		tooManyRetries = parcel.readInt() != 0;
		databaseError = parcel.readInt() != 0;
		fullSyncRequested = parcel.readInt() != 0;
		partialSyncUnavailable = parcel.readInt() != 0;
		moreRecordsToGet = parcel.readInt() != 0;
		delayUntil = parcel.readLong();
		stats = new SyncStats(parcel);
	}

	public int describeContents() {
		return 0;
	}

	public void writeToParcel(android.os.Parcel parcel, int flags) {
		parcel.writeInt(syncAlreadyInProgress ? 1 : 0);
		parcel.writeInt(tooManyDeletions ? 1 : 0);
		parcel.writeInt(tooManyRetries ? 1 : 0);
		parcel.writeInt(databaseError ? 1 : 0);
		parcel.writeInt(fullSyncRequested ? 1 : 0);
		parcel.writeInt(partialSyncUnavailable ? 1 : 0);
		parcel.writeInt(moreRecordsToGet ? 1 : 0);
		parcel.writeLong(delayUntil);
		stats.writeToParcel(parcel, flags);
	}

	public static final android.os.Parcelable.Creator<SyncResult> CREATOR = new android.os.Parcelable.Creator<SyncResult>() {
		public SyncResult createFromParcel(android.os.Parcel in) {
			return new SyncResult(in);
		}

		public SyncResult[] newArray(int size) {
			return new SyncResult[size];
		}
	};
}
