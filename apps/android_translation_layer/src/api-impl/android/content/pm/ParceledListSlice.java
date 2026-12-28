package android.content.pm;

import android.os.BadParcelableException;
import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;
import android.os.RemoteException;
import android.os.Parcelable;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

// BaseParceledListSlice's homogeneous list wire format, including continuation transactions.
public class ParceledListSlice<T extends Parcelable> implements Parcelable {
	private final List<T> mList;
	private int mInlineCountLimit = Integer.MAX_VALUE;
	private boolean mWritten;

	public ParceledListSlice(List<T> list) {
		mList = list;
	}

	public static <T extends Parcelable> ParceledListSlice<T> emptyList() {
		return new ParceledListSlice<T>(Collections.<T>emptyList());
	}

	public List<T> getList() {
		return mList;
	}

	public void setInlineCountLimit(int maxCount) {
		mInlineCountLimit = maxCount;
	}

	@Override
	public int describeContents() {
		int contents = 0;
		for (int i = 0; i < mList.size(); i++)
			contents |= mList.get(i).describeContents();
		return contents;
	}

	private static int writeChunk(List<? extends Parcelable> items, int index, int limit,
	                              Parcel dest, int flags) {
		Class<?> type = items.get(0).getClass();
		while (index < items.size() && index < limit && dest.dataSize() < IBinder.getSuggestedMaxIpcSizeBytes()) {
			Parcelable item = items.get(index++);
			if (item.getClass() != type) throw new IllegalArgumentException("Mixed item types in list");
			dest.writeInt(1);
			item.writeToParcel(dest, flags);
		}
		if (index < items.size()) dest.writeInt(0);
		return index;
	}

	@Override
	public synchronized void writeToParcel(Parcel dest, int flags) {
		if (mWritten) throw new IllegalStateException("List slice already parceled");
		mWritten = true;
		dest.writeInt(mList.size());
		if (mList.isEmpty()) return;
		dest.writeParcelableCreator(mList.get(0));
		int inline = writeChunk(mList, 0, mInlineCountLimit, dest, flags);
		if (inline == mList.size()) return;
		dest.writeStrongBinder(new Retriever(new ArrayList<>(mList), flags));
	}

	private static final class Retriever extends Binder {
		private List<? extends Parcelable> items;
		private final int parcelFlags;

		Retriever(List<? extends Parcelable> items, int flags) {
			this.items = items;
			this.parcelFlags = flags;
		}

		@Override protected synchronized boolean onTransact(int code, Parcel data, Parcel reply, int flags)
		    throws RemoteException {
			if (code != FIRST_CALL_TRANSACTION) return super.onTransact(code, data, reply, flags);
			int start = data.readInt();
			if (items == null || start < 0 || start >= items.size())
				throw new IllegalArgumentException("Invalid list offset " + start);
			reply.writeNoException();
			if (writeChunk(items, start, items.size(), reply, parcelFlags) == items.size()) items = null;
			return true;
		}
	}

	private static void readChunk(Parcel in, ClassLoader loader, Parcelable.Creator<?> creator,
	                              int count, List<Parcelable> items) {
		while (items.size() < count && in.readInt() != 0) {
			Object value = creator instanceof Parcelable.ClassLoaderCreator
			    ? ((Parcelable.ClassLoaderCreator<?>)creator).createFromParcel(in, loader) : creator.createFromParcel(in);
			if (!(value instanceof Parcelable) || (!items.isEmpty() && items.get(0).getClass() != value.getClass()))
				throw new BadParcelableException("Invalid list item");
			items.add((Parcelable)value);
		}
	}

	@SuppressWarnings("rawtypes")
	public static final Parcelable.Creator<ParceledListSlice> CREATOR = new Parcelable.ClassLoaderCreator<ParceledListSlice>() {
		@Override public ParceledListSlice createFromParcel(Parcel in) {
			return createFromParcel(in, null);
		}

		@Override public ParceledListSlice createFromParcel(Parcel in, ClassLoader loader) {
			int count = in.readInt();
			if (count < 0) throw new BadParcelableException("Negative list size");
			if (count == 0) return emptyList();
			List<Parcelable> items = new ArrayList<>();
			Parcelable.Creator<?> creator = in.readParcelableCreator(loader);
			if (creator == null) throw new BadParcelableException("Missing list item creator");
			readChunk(in, loader, creator, count, items);
			IBinder retriever = items.size() < count ? in.readStrongBinder() : null;
			while (items.size() < count) {
				int offset = items.size();
				Parcel request = Parcel.obtain();
				Parcel reply = Parcel.obtain();
				try {
					request.writeInt(offset);
					if (retriever == null || !retriever.transact(IBinder.FIRST_CALL_TRANSACTION, request, reply, 0))
						throw new BadParcelableException("Missing list continuation");
					reply.readException();
					readChunk(reply, loader, creator, count, items);
					if (items.size() == offset) throw new BadParcelableException("Empty list continuation");
				} catch (RemoteException e) {
					throw new BadParcelableException("Failed retrieving list at " + offset, e);
				} finally {
					request.recycle();
					reply.recycle();
				}
			}
			return new ParceledListSlice<>(items);
		}

		@Override public ParceledListSlice[] newArray(int size) {
			return new ParceledListSlice[size];
		}
	};
}
