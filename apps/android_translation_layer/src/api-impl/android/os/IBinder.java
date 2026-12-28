package android.os;

import java.io.FileDescriptor;

public interface IBinder {
	/** AOSP IBinder.MAX_IPC_SIZE, the recommended transaction size. */
	int MAX_IPC_SIZE = 64 * 1024;

	/** AOSP IBinder.getSuggestedMaxIpcSizeBytes(): the largest payload to send in one transaction */
	static int getSuggestedMaxIpcSizeBytes() {
		return MAX_IPC_SIZE;
	}


	int FIRST_CALL_TRANSACTION = 0x00000001;
	int LAST_CALL_TRANSACTION = 0x00ffffff;
	int INTERFACE_TRANSACTION = ('_' << 24) | ('N' << 16) | ('T' << 8) | 'F';
	int DUMP_TRANSACTION = ('_' << 24) | ('D' << 16) | ('M' << 8) | 'P';
	int FLAG_ONEWAY = 0x00000001;

	/* AOSP IBinder.DeathRecipient; a binder of the app's own process never dies */
	public interface DeathRecipient {
		public void binderDied();

		default void binderDied(IBinder who) {
			binderDied();
		}
	}

	void linkToDeath(DeathRecipient recipient, int flags) throws RemoteException;

	boolean unlinkToDeath(DeathRecipient recipient, int flags);

	public IInterface queryLocalInterface(String descriptor);

	boolean pingBinder();

	boolean isBinderAlive();

	void dump(FileDescriptor fd, String[] args) throws RemoteException;

	void dumpAsync(FileDescriptor fd, String[] args) throws RemoteException;

	public boolean transact(int code, Parcel data, Parcel reply, int flags) throws RemoteException;

	public String getInterfaceDescriptor();

	/* AOSP IBinder.FrozenStateChangeCallback */
	interface FrozenStateChangeCallback {
		int STATE_FROZEN = 0;

		int STATE_UNFROZEN = 1;

		void onFrozenStateChanged(IBinder who, int state);
	}

	/* AOSP IBinder defaults: a local Binder does not support it */
	default void addFrozenStateChangeCallback(java.util.concurrent.Executor executor, FrozenStateChangeCallback callback)
	    throws RemoteException {
		throw new UnsupportedOperationException();
	}

	default void addFrozenStateChangeCallback(FrozenStateChangeCallback callback) throws RemoteException {
		addFrozenStateChangeCallback(Runnable::run, callback);
	}

	default boolean removeFrozenStateChangeCallback(FrozenStateChangeCallback callback) {
		throw new UnsupportedOperationException();
	}
}
