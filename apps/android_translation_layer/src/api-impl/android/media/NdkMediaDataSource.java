package android.media;

/* libmediandk's NdkDataSource: the AMediaDataSource of AMediaExtractor_setDataSourceCustom() (a copy of its callbacks at
 * ptr) as the source of a MediaExtractor. libandroid registers the natives; it calls the AMediaDataSource's close
 * callback itself in AMediaExtractor_delete(), as ~NuMediaExtractor() does. */
final class NdkMediaDataSource extends MediaDataSource {
	private long ptr;

	private long handle() {
		if (ptr == 0)
			throw new IllegalStateException();
		return ptr;
	}

	NdkMediaDataSource(long ptr) {
		this.ptr = ptr;
	}

	@Override
	public synchronized int readAt(long position, byte[] buffer, int offset, int size) {
		return native_readAt(handle(), position, buffer, offset, size);
	}

	@Override
	public synchronized long getSize() {
		return native_getSize(handle());
	}

	@Override
	public synchronized void close() {
		// The owner runs the AMediaDataSource close callback in AMediaExtractor_delete.
		ptr = 0;
	}

	private static native int native_readAt(long ptr, long position, byte[] buffer, int offset, int size);
	private static native long native_getSize(long ptr);
}
