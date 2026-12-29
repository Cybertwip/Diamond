package android.app.job;

import android.net.Network;
import android.net.Uri;
import android.os.Parcelable;
import android.os.PersistableBundle;

public class JobParameters implements Parcelable {

	public static final Creator<JobParameters> CREATOR = null;

	public static final int STOP_REASON_UNDEFINED = 0;
	public static final int STOP_REASON_CANCELLED_BY_APP = 1;
	public static final int STOP_REASON_PREEMPT = 2;
	public static final int STOP_REASON_TIMEOUT = 3;
	public static final int STOP_REASON_DEVICE_STATE = 4;
	public static final int STOP_REASON_CONSTRAINT_BATTERY_NOT_LOW = 5;
	public static final int STOP_REASON_CONSTRAINT_CHARGING = 6;
	public static final int STOP_REASON_CONSTRAINT_CONNECTIVITY = 7;
	public static final int STOP_REASON_CONSTRAINT_DEVICE_IDLE = 8;
	public static final int STOP_REASON_CONSTRAINT_STORAGE_NOT_LOW = 9;
	public static final int STOP_REASON_QUOTA = 10;
	public static final int STOP_REASON_BACKGROUND_RESTRICTION = 11;
	public static final int STOP_REASON_APP_STANDBY = 12;
	public static final int STOP_REASON_USER = 13;
	public static final int STOP_REASON_SYSTEM_PROCESSING = 14;
	public static final int STOP_REASON_ESTIMATED_APP_LAUNCH_TIME_CHANGED = 15;
	public static final int STOP_REASON_TIMEOUT_ABANDONED = 16;

	JobInfo jobInfo;
	Uri[] triggeredContentUris;
	String[] triggeredContentAuthorities;
	int stopReason = STOP_REASON_UNDEFINED;
	String namespace;
	private boolean overrideDeadlineExpired;

	JobParameters(JobInfo jobInfo, String namespace) {
		this.jobInfo = jobInfo;
		this.namespace = namespace;
	}

	public int getJobId() {
		return jobInfo.getId();
	}

	/**
	 * Get the namespace this job was placed in.
	 */
	public String getJobNamespace() {
		return namespace;
	}

	/**
	 * Return the network that should be used to perform any network requests
	 * for this job, or {@code null} if the job did not ask for a network.
	 */
	public Network getNetwork() {
		/* there is always a network, as in ConnectivityManager.getActiveNetwork() */
		return jobInfo.networkType != JobInfo.NETWORK_TYPE_NONE ? new Network() : null;
	}

	public PersistableBundle getExtras() {
		return jobInfo.getExtras();
	}

	/* AOSP: the job's flags FLAG_USER_INITIATED/FLAG_EXPEDITED as the Builder set them */
	public boolean isUserInitiatedJob() {
		return jobInfo.isUserInitiated();
	}

	/* Freeze the result at dispatch. A job that finishes late did not necessarily start late. */
	void dispatched(long elapsedMillis) {
		overrideDeadlineExpired = jobInfo.hasLateConstraint() && !jobInfo.isPeriodic()
		    && elapsedMillis >= jobInfo.getMaxExecutionDelayMillis();
	}

	public boolean isOverrideDeadlineExpired() {
		return overrideDeadlineExpired;
	}

	public boolean isExpeditedJob() {
		return jobInfo.isExpedited();
	}

	/* AOSP JobParameters.getTransientExtras()/getClipData()/getClipGrantFlags(): from the JobInfo */
	public android.os.Bundle getTransientExtras() {
		return jobInfo.getTransientExtras();
	}

	public android.content.ClipData getClipData() {
		return jobInfo.getClipData();
	}

	public int getClipGrantFlags() {
		return jobInfo.getClipGrantFlags();
	}

	/* AOSP: STOP_REASON_UNDEFINED until onStopJob() was called, then the reason of the stop */
	public int getStopReason() {
		return stopReason;
	}

	/* the work of JobScheduler.enqueue(), which AOSP keeps in JobStatus and hands out through IJobCallback */
	private final java.util.ArrayDeque<JobWorkItem> pendingWork = new java.util.ArrayDeque<>();
	private final java.util.ArrayList<JobWorkItem> executingWork = new java.util.ArrayList<>();
	private int nextWorkId = 1;
	private boolean finished;

	synchronized boolean enqueueWork(JobWorkItem work) {
		if (finished)
			return false;
		work.mWorkId = nextWorkId++;
		pendingWork.add(work);
		return true;
	}

	/* AOSP JobParameters.dequeueWork(): the next work item, or null when there is none left, which ends the job
	 * (JobServiceContext.doDequeueWork()) once no item is executing any more */
	public JobWorkItem dequeueWork() {
		synchronized (this) {
			JobWorkItem work = pendingWork.poll();
			if (work != null) {
				work.mDeliveryCount++;
				executingWork.add(work);
				return work;
			}
			if (!executingWork.isEmpty())
				return null;
		}
		finish();
		return null;
	}

	/* AOSP JobParameters.completeWork() */
	public void completeWork(JobWorkItem work) {
		synchronized (this) {
			if (!executingWork.remove(work)) {
				throw new IllegalArgumentException("Given work is not active: " + work);
			}
		}
	}

	/* the job is done (jobFinished() or the last work dequeued): JobScheduler forgets it */
	void finish() {
		synchronized (this) {
			if (finished)
				return;
			finished = true;
		}
		jobInfo.running = false;
		if (jobInfo.workParams == this)
			jobInfo.workParams = null;
		JobScheduler.pendingJobs(namespace).remove(jobInfo.getId());
	}

	/* AOSP JobParameters: the URIs (at most 50) and authorities of the content changes that triggered the job,
	 * null when no change did */
	public Uri[] getTriggeredContentUris() {
		return triggeredContentUris;
	}

	public String[] getTriggeredContentAuthorities() {
		return triggeredContentAuthorities;
	}
}
