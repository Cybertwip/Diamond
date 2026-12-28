package android.os;

import android.atl.ATLLoadedApp;
import android.atl.annotation.Export;
import android.content.Context;
import android.os.Parcelable.Creator;
import android.text.TextUtils;
import android.util.SparseArray;
import android.util.SparseBooleanArray;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.File;
import java.io.FileDescriptor;
import java.io.IOException;
import java.io.InputStream;
import java.io.ObjectInputStream;
import java.io.ObjectOutputStream;
import java.io.OutputStream;
import java.io.Serializable;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

public class Parcel {

	private DataInputStream is;
	private DataOutputStream os;
	private byte[] data;
	private int pos;
	private int size;
	private boolean hasFileDescriptors;
	private ArrayList<IBinder> binders;
	private ArrayList<FileDescriptor> fds;
	/* received from another process: the parcel owns its descriptors; the first read takes one over */
	private boolean[] fdTaken;
	/* descriptors to close once the parcel is sent (PARCELABLE_WRITE_RETURN_VALUE) */
	private ArrayList<FileDescriptor> fdsToClose;

	// Only plain parcels can reuse this storage. The GVariant subclasses
	// consume and produce bytes through their own native methods.
	private static final ThreadLocal<Parcel> spare = new ThreadLocal<>();
	private static final int MAX_SPARE_BYTES = 16384;
	private static final byte[] EMPTY = new byte[0];
	private boolean recycled;
	private boolean transportBuffer;

	protected Parcel() {
		data = EMPTY;
	}

	private DataInputStream input() {
		if (is == null) is = new DataInputStream(new InputStream() {
			@Override public int read() {
				return readByte() & 255;
			}
			@Override public int read(byte[] bytes, int off, int len) throws IOException {
				if (Parcel.this.getClass() != Parcel.class) return super.read(bytes, off, len);
				if (len == 0) return 0;
				int n = Math.min(len, size - pos);
				if (n <= 0) return -1;
				System.arraycopy(data, pos, bytes, off, n);
				pos += n;
				return n;
			}
		});
		return is;
	}

	private DataOutputStream output() {
		if (os == null) os = new DataOutputStream(new OutputStream() {
			@Override public void write(int b) {
				writeByte((byte)b);
			}
			@Override public void write(byte[] bytes, int off, int len) {
				writeBytes(bytes, off, len);
			}
		});
		return os;
	}

	public static Parcel obtain() {
		Parcel result = spare.get();
		if (result == null) return new Parcel();
		spare.set(null);
		result.recycled = false;
		return result;
	}

	/* AOSP Parcel.obtain(IBinder) marks the parcel as belonging to the binder, for the leak tracking of the
	 * transaction; ATL's parcels are plain objects */
	public static Parcel obtain(IBinder binder) {
		return obtain();
	}

	public static final Parcelable.Creator<String> STRING_CREATOR = new Parcelable.Creator<String>() {
		public String createFromParcel(Parcel source) {
			return source.readString();
		}

		public String[] newArray(int size) {
			return new String[size];
		}
	};

	/* AOSP Parcel.writeParcelableCreator(): the name of the class, from which readParcelableCreator() finds CREATOR */
	public final void writeParcelableCreator(Parcelable p) {
		writeString(p.getClass().getName());
	}

	public void recycle() {
		if (recycled) return;
		recycled = true;
		dropObjects();
		pos = size = 0;
		propagateAllowBlocking = false;
		// Never hand storage received from another owner to the next caller of obtain().
		if (transportBuffer) {
			data = EMPTY;
			transportBuffer = false;
		}
		if (getClass() == Parcel.class && data.length <= MAX_SPARE_BYTES && spare.get() == null)
			spare.set(this);
		else
			data = EMPTY;
	}

	private void dropObjects() {
		if (fdTaken != null) {
			for (int i = 0; i < fdTaken.length; i++)
				if (!fdTaken[i]) libcore.io.IoUtils.closeQuietly(fds.get(i));
		}
		if (fdsToClose != null) {
			for (FileDescriptor fd : fdsToClose) libcore.io.IoUtils.closeQuietly(fd);
		}
		fds = fdsToClose = null;
		fdTaken = null;
		binders = null;
		hasFileDescriptors = false;
	}

	// Reserve the whole operation before writing. Never expose a previous
	// message when the caller seeks past the end of a recycled buffer.
	private int reserve(int count) {
		int start = pos;
		if (count < 0 || count > Integer.MAX_VALUE - start)
			throw new IllegalArgumentException();
		int end = start + count;
		if (end > data.length)
			data = Arrays.copyOf(data, Math.max(end, data.length * 2 + 64));
		if (start > size)
			Arrays.fill(data, size, start, (byte)0);
		if (end > size) size = end;
		pos = end;
		return start;
	}

	private void writeBytes(byte[] bytes, int offset, int length) {
		if (getClass() != Parcel.class) {
			for (int i = 0; i < length; i++) writeByte(bytes[offset + i]);
		} else {
			int start = reserve(length);
			System.arraycopy(bytes, offset, data, start, length);
		}
	}

	private void readBytes(byte[] bytes) {
		if (getClass() != Parcel.class) {
			for (int i = 0; i < bytes.length; i++) bytes[i] = readByte();
		} else {
			int n = Math.min(bytes.length, Math.max(0, size - pos));
			if (n > 0) System.arraycopy(data, pos, bytes, 0, n);
			pos += n;
			if (n != bytes.length) Arrays.fill(bytes, n, bytes.length, (byte)0);
		}
	}

	public void writeByte(byte value) {
		int start = reserve(1);
		data[start] = value;
	}

	public byte readByte() {
		return pos < size ? data[pos++] : 0;
	}

	// ATL's existing IPC and persisted parcels use DataOutputStream byte
	// order. Preserve partial reads, including zero padding beyond the end.
	private void putInt(int start, int value) {
		data[start] = (byte)(value >>> 24);
		data[start + 1] = (byte)(value >>> 16);
		data[start + 2] = (byte)(value >>> 8);
		data[start + 3] = (byte)value;
	}

	private int takeInt() {
		if (getClass() != Parcel.class || size - pos < 4)
			return readByte() << 24 | (readByte() & 255) << 16 | (readByte() & 255) << 8 | (readByte() & 255);
		int start = pos;
		pos += 4;
		return data[start] << 24 | (data[start + 1] & 255) << 16 | (data[start + 2] & 255) << 8 | (data[start + 3] & 255);
	}

	public void writeInt(int value) {
		if (getClass() == Parcel.class) {
			putInt(reserve(4), value);
		} else {
			for (int i = 24; i >= 0; i -= 8) writeByte((byte)(value >>> i));
		}
	}

	public int readInt() {
		return takeInt();
	}

	public void writeShort(short value) {
		if (getClass() == Parcel.class) {
			int start = reserve(2);
			data[start] = (byte)(value >>> 8);
			data[start + 1] = (byte)value;
		} else {
			writeByte((byte)(value >>> 8));
			writeByte((byte)value);
		}
	}

	public short readShort() {
		return (short)(readByte() << 8 | (readByte() & 255));
	}

	public void writeLong(long value) {
		if (getClass() == Parcel.class) {
			int start = reserve(8);
			putInt(start, (int)(value >>> 32));
			putInt(start + 4, (int)value);
		} else {
			for (int i = 56; i >= 0; i -= 8) writeByte((byte)(value >>> i));
		}
	}

	public long readLong() {
		return ((long)takeInt() << 32) | (takeInt() & 0xffffffffL);
	}

	public void writeFloat(float value) {
		int bits = Float.floatToIntBits(value);
		if (getClass() == Parcel.class)
			putInt(reserve(4), bits);
		else
			for (int i = 24; i >= 0; i -= 8) writeByte((byte)(bits >>> i));
	}

	public float readFloat() {
		return Float.intBitsToFloat(takeInt());
	}

	public void writeDouble(double value) {
		writeLong(Double.doubleToLongBits(value));
	}

	public double readDouble() {
		return Double.longBitsToDouble(readLong());
	}

	/* like AOSP, a boolean is an int: GMS SafeParcelReader reads typed arrays and lists through
	 * createTypedArray(), whose items start with readInt() != 0 (AOSP readTypedObject()) */
	public void writeBoolean(boolean value) {
		writeInt(value ? 1 : 0);
	}

	public boolean readBoolean() {
		return readInt() != 0;
	}

	public void writeIntArray(int[] value) {
		int len = value == null ? -1 : value.length;
		writeInt(len);
		for (int i = 0; i < len; i++)
			writeInt(value[i]);
	}

	public void readIntArray(int[] value) {
		int len = readInt();
		if (value.length != len)
			throw new RuntimeException("array length mismatch");
		for (int i = 0; i < len; i++)
			value[i] = readInt();
	}

	public int[] createIntArray() {
		int len = readInt();
		if (len == -1)
			return null;
		int[] value = new int[len];
		for (int i = 0; i < len; i++)
			value[i] = readInt();
		return value;
	}

	public void writeLongArray(long[] value) {
		int len = value == null ? -1 : value.length;
		writeInt(len);
		for (int i = 0; i < len; i++)
			writeLong(value[i]);
	}

	public void readLongArray(long[] value) {
		int len = readInt();
		if (value.length != len)
			throw new RuntimeException("array length mismatch");
		for (int i = 0; i < len; i++)
			value[i] = readLong();
	}

	public long[] createLongArray() {
		int len = readInt();
		if (len == -1)
			return null;
		long[] value = new long[len];
		for (int i = 0; i < len; i++)
			value[i] = readLong();
		return value;
	}

	public void writeByteArray(byte[] value) {
		int len = value == null ? -1 : value.length;
		writeInt(len);
		if (value != null) writeBytes(value, 0, len);
	}

	public void writeByteArray(byte[] value, int offset, int length) {
		if (value == null) {
			writeInt(-1);
			return;
		}
		if (offset < 0 || length < 0 || offset > value.length - length)
			throw new ArrayIndexOutOfBoundsException();
		writeInt(length);
		// Copy AOSP bug to pass CTS test
		if (ATLLoadedApp.getPrimaryApplication().pkg.applicationInfo.targetSdkVersion < 11)
			offset = 0;
		writeBytes(value, offset, length);
	}

	public void readByteArray(byte[] value) {
		int len = readInt();
		if (value.length != len)
			throw new RuntimeException("array length mismatch");
		readBytes(value);
	}

	public byte[] createByteArray() {
		int len = readInt();
		if (len == -1)
			return null;
		byte[] value = new byte[len];
		readBytes(value);
		return value;
	}

	public void writeCharArray(char[] value) {
		int len = value == null ? -1 : value.length;
		writeInt(len);
		for (int i = 0; i < len; i++)
			writeShort((short)value[i]);
	}

	public void readCharArray(char[] value) {
		int len = readInt();
		if (value.length != len)
			throw new RuntimeException("array length mismatch");
		for (int i = 0; i < len; i++)
			value[i] = (char)readShort();
	}

	public char[] createCharArray() {
		int len = readInt();
		if (len == -1)
			return null;
		char[] value = new char[len];
		for (int i = 0; i < len; i++)
			value[i] = (char)readShort();
		return value;
	}

	public void writeBooleanArray(boolean[] value) {
		int len = value == null ? -1 : value.length;
		writeInt(len);
		for (int i = 0; i < len; i++)
			writeBoolean(value[i]);
	}

	public void readBooleanArray(boolean[] value) {
		int len = readInt();
		if (value.length != len)
			throw new RuntimeException("array length mismatch");
		for (int i = 0; i < len; i++)
			value[i] = readBoolean();
	}

	public boolean[] createBooleanArray() {
		int len = readInt();
		if (len == -1)
			return null;
		boolean[] value = new boolean[len];
		for (int i = 0; i < len; i++)
			value[i] = readBoolean();
		return value;
	}

	public void writeFloatArray(float[] value) {
		int len = value == null ? -1 : value.length;
		writeInt(len);
		for (int i = 0; i < len; i++)
			writeFloat(value[i]);
	}

	public void readFloatArray(float[] value) {
		int len = readInt();
		if (value.length != len)
			throw new RuntimeException("array length mismatch");
		for (int i = 0; i < len; i++)
			value[i] = readFloat();
	}

	public float[] createFloatArray() {
		int len = readInt();
		if (len == -1)
			return null;
		float[] value = new float[len];
		for (int i = 0; i < len; i++)
			value[i] = readFloat();
		return value;
	}

	public void writeDoubleArray(double[] value) {
		int len = value == null ? -1 : value.length;
		writeInt(len);
		for (int i = 0; i < len; i++)
			writeDouble(value[i]);
	}

	public void readDoubleArray(double[] value) {
		int len = readInt();
		if (value.length != len)
			throw new RuntimeException("array length mismatch");
		for (int i = 0; i < len; i++)
			value[i] = readDouble();
	}

	public double[] createDoubleArray() {
		int len = readInt();
		if (len == -1)
			return null;
		double[] value = new double[len];
		for (int i = 0; i < len; i++)
			value[i] = readDouble();
		return value;
	}

	public void writeString(String value) {
		try {
			if (value == null)
				writeShort((short)-1);
			else
				output().writeUTF(value);
		} catch (IOException e) {
			throw new RuntimeException(e);
		}
	}

	public String readString() {
		if (size - pos < 2)
			return null; // past the end, like AOSP
		try {
			int len = readShort();
			if (len == -1)
				return null;
			pos -= 2;
			return input().readUTF();
		} catch (IOException e) {
			throw new RuntimeException(e);
		}
	}

	public void writeBundle(Bundle value) {
		writeMap(value == null ? null : value.mMap);
	}

	public Bundle readBundle(ClassLoader loader) throws ReflectiveOperationException {
		int size = readInt();
		if (size == -1)
			return null;
		Bundle bundle = new Bundle();
		for (int i = 0; i < size; i++) {
			String key = readString();
			Object value = readValue(loader);
			bundle.mMap.put(key, value);
		}
		return bundle;
	}

	/** As in android-14: a Bundle that cannot be read throws the unchecked BadParcelableException. */
	public Bundle readBundle() {
		try {
			return readBundle(getClass().getClassLoader());
		} catch (ReflectiveOperationException e) {
			throw new BadParcelableException(e);
		}
	}

	/** Flatten a PersistableBundle into the parcel at the current dataPosition(); null is written as -1. */
	public final void writePersistableBundle(PersistableBundle val) {
		writeMap(val == null ? null : val.mMap);
	}

	/** Read and return a new PersistableBundle object from the parcel at the current dataPosition(), or null. */
	public final PersistableBundle readPersistableBundle() {
		return readPersistableBundle(null);
	}

	/** Same as {@link #readPersistableBundle()} but explicitly specifying the ClassLoader. */
	public final PersistableBundle readPersistableBundle(ClassLoader loader) {
		int size = readInt();
		if (size == -1)
			return null;
		PersistableBundle bundle = new PersistableBundle(size);
		try {
			for (int i = 0; i < size; i++) {
				String key = readString();
				bundle.mMap.put(key, readValue(loader));
			}
		} catch (ReflectiveOperationException e) {
			throw new BadParcelableException(e);
		}
		return bundle;
	}

	public void writeInterfaceToken(String value) {
		writeString(value);
	}

	public void enforceInterface(String value) {
		if (!value.equals(readString()))
			throw new SecurityException("Interface mismatch");
	}

	@Export
	public void writeParcelable(Parcelable p, int flags) {
		writeString(p != null ? p.getClass().getName() : null);
		if (p != null)
			p.writeToParcel(this, flags);
	}

	/* AOSP Parcel.readParcelable(ClassLoader): the type is the caller's; a null loader is the framework's */
	@Export
	@SuppressWarnings("unchecked")
	public <T extends Parcelable> T readParcelable(ClassLoader loader) {
		String className = readString();
		if (className == null)
			return null;
		if (loader == null)
			loader = Parcel.class.getClassLoader();
		try {
			Parcelable.Creator<?> creator = (Parcelable.Creator<?>)loader.loadClass(className).getField("CREATOR").get(null);
			return (T)creator.createFromParcel(this);
		} catch (ReflectiveOperationException | IllegalArgumentException e) {
			throw new BadParcelableException(e);
		}
	}

	/* AOSP Parcel.readParcelableCreator(ClassLoader): the creator of the class named in the parcel, without the
	 * sPairedCreators cache (only a speed-up) */
	public final Parcelable.Creator<?> readParcelableCreator(ClassLoader loader) {
		return readParcelableCreatorInternal(loader, null);
	}

	/* AOSP Parcel.readParcelableCreator(ClassLoader, Class) */
	public <T> Parcelable.Creator<T> readParcelableCreator(ClassLoader loader, Class<T> clazz) {
		java.util.Objects.requireNonNull(clazz);
		return readParcelableCreatorInternal(loader, clazz);
	}

	/* AOSP Parcel.readParcelableCreatorInternal(): clazz == null performs no type check */
	@SuppressWarnings("unchecked")
	private <T> Parcelable.Creator<T> readParcelableCreatorInternal(ClassLoader loader, Class<T> clazz) {
		String name = readString();
		if (name == null)
			return null;

		Parcelable.Creator<?> creator;
		try {
			ClassLoader parcelableClassLoader = (loader == null ? getClass().getClassLoader() : loader);
			Class<?> parcelableClass = Class.forName(name, false, parcelableClassLoader);
			if (!Parcelable.class.isAssignableFrom(parcelableClass)) {
				throw new BadParcelableException("Parcelable protocol requires subclassing from Parcelable on class " + name);
			}
			if (clazz != null && !clazz.isAssignableFrom(parcelableClass)) {
				throw new BadTypeParcelableException("Parcelable creator " + name + " is not a subclass of required class "
				                                     + clazz.getName() + " provided in the parameter");
			}
			java.lang.reflect.Field f = parcelableClass.getField("CREATOR");
			if ((f.getModifiers() & java.lang.reflect.Modifier.STATIC) == 0) {
				throw new BadParcelableException("Parcelable protocol requires the CREATOR object to be static on class " + name);
			}
			if (!Parcelable.Creator.class.isAssignableFrom(f.getType())) {
				throw new BadParcelableException("Parcelable protocol requires a Parcelable.Creator object called CREATOR on class " + name);
			}
			creator = (Parcelable.Creator<?>)f.get(null);
		} catch (IllegalAccessException e) {
			throw new BadParcelableException("IllegalAccessException when unmarshalling: " + name, e);
		} catch (ClassNotFoundException e) {
			throw new BadParcelableException("ClassNotFoundException when unmarshalling: " + name, e);
		} catch (NoSuchFieldException e) {
			throw new BadParcelableException("Parcelable protocol requires a Parcelable.Creator object called CREATOR on class " + name, e);
		}
		if (creator == null) {
			throw new BadParcelableException("Parcelable protocol requires a non-null Parcelable.Creator object called CREATOR on class " + name);
		}
		return (Parcelable.Creator<T>)creator;
	}

	/** android-14 Parcel.writeString8(): a null-safe UTF-8 string (here the same wire format as writeString()). */
	public void writeString8(String val) {
		writeString(val);
	}

	public String readString8() {
		return readString();
	}

	/** android-14 Parcel.writeString8Array(): the same wire format as writeStringArray(). */
	public void writeString8Array(String[] val) {
		writeStringArray(val);
	}

	public String[] createString8Array() {
		return createStringArray();
	}

	/** android-14 Parcel.writeCharSequence(): the same format as TextUtils.writeToParcel(). */
	public void writeCharSequence(CharSequence val) {
		TextUtils.writeToParcel(val, this, 0);
	}

	public CharSequence readCharSequence() {
		return TextUtils.CHAR_SEQUENCE_CREATOR.createFromParcel(this);
	}

	/** android-14 Parcel.writeCharSequenceArray(): the length (-1 for null), then each element as writeCharSequence(). */
	public void writeCharSequenceArray(CharSequence[] val) {
		if (val != null) {
			writeInt(val.length);
			for (CharSequence cs : val) {
				writeCharSequence(cs);
			}
		} else {
			writeInt(-1);
		}
	}

	public CharSequence[] readCharSequenceArray() {
		int n = readInt();
		if (n < 0) {
			return null;
		}
		CharSequence[] array = new CharSequence[n];
		for (int i = 0; i < n; i++) {
			array[i] = readCharSequence();
		}
		return array;
	}

	/** android-14 Parcel.writeArraySet(): the size (-1 for null), then each value as writeValue(). */
	public void writeArraySet(android.util.ArraySet<? extends Object> val) {
		int size = val != null ? val.size() : -1;
		writeInt(size);
		for (int i = 0; i < size; i++) {
			writeValue(val.valueAt(i));
		}
	}

	public android.util.ArraySet<? extends Object> readArraySet(ClassLoader loader) {
		int size = readInt();
		if (size < 0) {
			return null;
		}
		android.util.ArraySet<Object> set = new android.util.ArraySet<>(size);
		try {
			for (int i = 0; i < size; i++) {
				set.add(readValue(loader));
			}
		} catch (ReflectiveOperationException e) {
			throw new BadParcelableException(e);
		}
		return set;
	}

	/** android-14 Parcel.writeTypedObject(): a presence flag, then the object. */
	public <T extends Parcelable> void writeTypedObject(T val, int parcelableFlags) {
		if (val != null) {
			writeInt(1);
			val.writeToParcel(this, parcelableFlags);
		} else {
			writeInt(0);
		}
	}

	public <T> T readTypedObject(Parcelable.Creator<T> c) {
		if (readInt() != 0) {
			return c.createFromParcel(this);
		} else {
			return null;
		}
	}

	/** android-14 Parcel.readParcelable(ClassLoader, Class): the result must be of the requested type. */
	public <T> T readParcelable(ClassLoader loader, Class<T> clazz) {
		Parcelable p = readParcelable(loader != null ? loader : getClass().getClassLoader());
		if (p != null && !clazz.isInstance(p)) {
			throw new BadParcelableException("Parcelable " + p.getClass().getName() + " is not a " + clazz.getName());
		}
		return (T)p;
	}

	public void writeStringArray(String[] strings) {
		int len = strings == null ? -1 : strings.length;
		writeInt(len);
		for (int i = 0; i < len; i++)
			writeString(strings[i]);
	}

	public void readStringArray(String[] strings) {
		int size = readInt();
		if (strings.length != size)
			throw new RuntimeException("array length mismatch");
		for (int i = 0; i < size; i++)
			strings[i] = readString();
	}

	/** android-14 Parcel.readStringArray(): same as createStringArray(). */
	public String[] readStringArray() {
		return createStringArray();
	}

	public String[] createStringArray() {
		int len = readInt();
		if (len == -1)
			return null;
		String[] strings = new String[len];
		for (int i = 0; i < len; i++)
			strings[i] = readString();
		return strings;
	}

	public void writeStringList(List<String> strings) {
		int len = strings == null ? -1 : strings.size();
		writeInt(len);
		for (int i = 0; i < len; i++)
			writeString(strings.get(i));
	}

	public void readStringList(List<String> strings) {
		int size = readInt();
		strings.clear();
		for (int i = 0; i < size; i++)
			strings.add(readString());
	}

	public ArrayList<String> createStringArrayList() {
		int len = readInt();
		if (len == -1)
			return null;
		ArrayList<String> strings = new ArrayList<String>(len);
		for (int i = 0; i < len; i++)
			strings.add(readString());
		return strings;
	}

	public void writeList(List<?> list) {
		int len = list == null ? -1 : list.size();
		writeInt(len);
		for (int i = 0; i < len; i++)
			writeValue(list.get(i));
	}

	public void readList(List<Object> list, ClassLoader loader) throws ReflectiveOperationException {
		int size = readInt();
		list.clear();
		for (int i = 0; i < size; i++)
			list.add(readValue(loader));
	}

	public void writeMap(Map<String, ?> map) {
		if (map == null) {
			writeInt(-1);
			return;
		}
		writeInt(map.size());
		for (Map.Entry<String, ?> entry : map.entrySet()) {
			writeString(entry.getKey());
			writeValue(entry.getValue());
		}
	}

	/* AOSP Parcel.readMap(): no checked exception, a class that cannot be loaded is a BadParcelableException */
	public final void readMap(Map outVal, ClassLoader loader) {
		int size = readInt();
		outVal.clear();
		try {
			for (int i = 0; i < size; i++) {
				String key = readString();
				Object value = readValue(loader);
				outVal.put(key, value);
			}
		} catch (ReflectiveOperationException e) {
			throw new BadParcelableException(e);
		}
	}

	public HashMap<String, Object> readHashMap(ClassLoader loader) throws ReflectiveOperationException {
		int size = readInt();
		if (size == -1)
			return null;
		HashMap<String, Object> map = new HashMap<>(size);
		for (int i = 0; i < size; i++) {
			String key = readString();
			Object value = readValue(loader);
			map.put(key, value);
		}
		return map;
	}

	public void writeSparseArray(SparseArray<?> array) {
		int len = array == null ? -1 : array.size();
		writeInt(len);
		for (int i = 0; i < len; i++) {
			writeInt(array.keyAt(i));
			writeValue(array.valueAt(i));
		}
	}

	/* AOSP Parcel.readSparseArray(): no checked exception, a class that cannot be loaded is a BadParcelableException */
	public <T> SparseArray<T> readSparseArray(ClassLoader loader) {
		int size = readInt();
		if (size == -1)
			return null;
		SparseArray<T> array = new SparseArray<>(size);
		try {
			for (int i = 0; i < size; i++) {
				int key = readInt();
				T value = (T)readValue(loader);
				array.put(key, value);
			}
		} catch (ReflectiveOperationException e) {
			throw new BadParcelableException(e);
		}
		return array;
	}

	public void writeSparseBooleanArray(SparseBooleanArray array) {
		int len = array == null ? -1 : array.size();
		writeInt(len);
		for (int i = 0; i < len; i++) {
			writeInt(array.keyAt(i));
			writeBoolean(array.valueAt(i));
		}
	}

	public SparseBooleanArray readSparseBooleanArray() {
		int size = readInt();
		if (size == -1)
			return null;
		SparseBooleanArray array = new SparseBooleanArray(size);
		for (int i = 0; i < size; i++) {
			int key = readInt();
			boolean value = readBoolean();
			array.put(key, value);
		}
		return array;
	}

	public void writeParcelableArray(Parcelable[] array, int flags) {
		int len = array == null ? -1 : array.length;
		writeInt(len);
		for (int i = 0; i < len; i++)
			writeParcelable(array[i], flags);
	}

	public Parcelable[] readParcelableArray(ClassLoader loader) throws ReflectiveOperationException {
		int size = readInt();
		if (size == -1)
			return null;
		Parcelable[] array = new Parcelable[size];
		for (int i = 0; i < size; i++)
			array[i] = readParcelable(loader);
		return array;
	}

	public void writeTypedArray(Parcelable[] array, int flags) {
		int len = array == null ? -1 : array.length;
		writeInt(len);
		for (int i = 0; i < len; i++) {
			writeBoolean(array[i] != null);
			if (array[i] != null)
				array[i].writeToParcel(this, flags);
		}
	}

	/* AOSP Parcel.readTypedArray(T[], Parcelable.Creator<T>): generic, no checked exception */
	public final <T> void readTypedArray(T[] array, Parcelable.Creator<T> creator) {
		int size = readInt();
		if (array.length != size)
			throw new RuntimeException("array length mismatch");
		for (int i = 0; i < size; i++) {
			if (readBoolean())
				array[i] = creator.createFromParcel(this);
			else
				array[i] = null;
		}
	}

	public <T> T[] createTypedArray(Parcelable.Creator<T> creator) {
		int size = readInt();
		if (size == -1)
			return null;
		T[] array = creator.newArray(size);
		for (int i = 0; i < size; i++) {
			if (readBoolean())
				array[i] = creator.createFromParcel(this);
		}
		return array;
	}

	/**
	 * Flatten a List containing arbitrary Parcelable objects into the parcel at the current dataPosition()
	 * (a null list as -1); read back with {@link #readParcelableList(List, ClassLoader, Class)}.
	 */
	public <T extends Parcelable> void writeParcelableList(List<T> val, int flags) {
		if (val == null) {
			writeInt(-1);
			return;
		}
		int n = val.size();
		writeInt(n);
		for (int i = 0; i < n; i++)
			writeParcelable(val.get(i), flags);
	}

	/**
	 * Read into the given List items Parcelable objects that were written with writeParcelableList().
	 * Existing items of the list are reused as far as it reaches, the rest is added or removed, as in AOSP.
	 * @return the list that was passed in (cleared if a null list was written)
	 */
	public <T> List<T> readParcelableList(List<T> list, ClassLoader cl, Class<? extends T> clazz) {
		int n = readInt();
		if (n == -1) {
			list.clear();
			return list;
		}
		int i = 0;
		for (; i < n; i++) {
			T item = (T)readParcelable(cl, clazz);
			if (i < list.size())
				list.set(i, item);
			else
				list.add(item);
		}
		for (; i < list.size(); i++)
			list.remove(list.size() - 1);
		return list;
	}

	/* AOSP Parcel.writeTypedList(List, int): as writeTypedList(List) (same layout, read by readTypedList()) with the
	 * given parcelable flags */
	public <T extends Parcelable> void writeTypedList(List<T> list, int parcelableFlags) {
		int len = list == null ? -1 : list.size();
		writeInt(len);
		for (int i = 0; i < len; i++) {
			writeBoolean(list.get(i) != null);
			if (list.get(i) != null)
				list.get(i).writeToParcel(this, parcelableFlags);
		}
	}

	public <T extends Parcelable> void writeTypedList(List<T> list) {
		int len = list == null ? -1 : list.size();
		writeInt(len);
		for (int i = 0; i < len; i++) {
			writeBoolean(list.get(i) != null);
			if (list.get(i) != null)
				list.get(i).writeToParcel(this, 0);
		}
	}

	public <T> void readTypedList(List<T> list, Parcelable.Creator<T> creator) {
		int size = readInt();
		list.clear();
		for (int i = 0; i < size; i++) {
			if (readBoolean())
				list.add(creator.createFromParcel(this));
			else
				list.add(null);
		}
	}

	public <T> ArrayList<T> createTypedArrayList(Parcelable.Creator<T> creator) {
		int size = readInt();
		if (size == -1)
			return null;
		ArrayList<T> list = new ArrayList<>(size);
		for (int i = 0; i < size; i++) {
			if (readBoolean())
				list.add(creator.createFromParcel(this));
			else
				list.add(null);
		}
		return list;
	}

	public void writeArray(Object[] array) {
		int len = array == null ? -1 : array.length;
		writeInt(len);
		for (int i = 0; i < len; i++) {
			writeValue(array[i]);
		}
	}

	public Object[] readArray(ClassLoader loader) throws ReflectiveOperationException {
		int size = readInt();
		if (size == -1)
			return null;
		Object[] array = new Object[size];
		for (int i = 0; i < size; i++)
			array[i] = readValue(loader);
		return array;
	}

	public ArrayList<Object> readArrayList(ClassLoader loader) throws ReflectiveOperationException {
		int size = readInt();
		if (size == -1)
			return null;
		ArrayList<Object> list = new ArrayList<>(size);
		for (int i = 0; i < size; i++)
			list.add(readValue(loader));
		return list;
	}

	public void writeSerializable(Serializable serializable) {
		try {
			new ObjectOutputStream(output()).writeObject(serializable);
		} catch (IOException e) {
			throw new RuntimeException(e);
		}
	}

	public Serializable readSerializable() throws ReflectiveOperationException {
		try {
			return (Serializable) new ObjectInputStream(input()).readObject();
		} catch (IOException e) {
			throw new RuntimeException(e);
		}
	}

	/**
	 * Read a new Serializable object from a Parcel, as in android-14: the class is looked up with the given
	 * loader (if not null), and an object that is not an instance of clazz throws a BadParcelableException.
	 */
	public <T> T readSerializable(ClassLoader loader, Class<T> clazz) {
		java.util.Objects.requireNonNull(clazz);
		Object object;
		try {
			object = new ObjectInputStream(input()) {
				@Override
				protected Class<?> resolveClass(java.io.ObjectStreamClass desc) throws IOException, ClassNotFoundException {
					if (loader != null) {
						try {
							return Class.forName(desc.getName(), false, loader);
						} catch (ClassNotFoundException e) {
							// fall back to the default lookup
						}
					}
					return super.resolveClass(desc);
				}
			}.readObject();
		} catch (IOException e) {
			throw new RuntimeException(e);
		} catch (ClassNotFoundException e) {
			throw new RuntimeException("Parcelable encountered ClassNotFoundException reading a Serializable object (name = " + e.getMessage() + ")", e);
		}
		if (object != null && !clazz.isInstance(object)) {
			throw new BadParcelableException("Serializable object " + object.getClass().getName() + " is not a subclass of required class " + clazz.getName() + " provided in the parameter");
		}
		return clazz.cast(object);
	}

	public void writeException(Exception e) throws Exception {
		if (!(e instanceof BadParcelableException || e instanceof IllegalArgumentException || e instanceof IllegalStateException || e instanceof NullPointerException || e instanceof SecurityException || e instanceof UnsupportedOperationException))
			throw e;
		writeSerializable(e);
	}

	public void writeNoException() {
		writeSerializable(null);
	}

	/* Parcel.readException(int, String) of AOSP: the exception for the code of the reply header (the codes of
	 * Parcel.EX_*), thrown without a throws clause. ATL's own reply format is read by readException(). */
	public final void readException(int code, String msg) {
		String remoteStackTrace = null;
		final int remoteStackPayloadSize = readInt();
		if (remoteStackPayloadSize > 0) {
			remoteStackTrace = readString();
		}
		Exception e = createException(code, msg);
		// Attach remote stack trace if available (AOSP ExceptionUtils.appendCause)
		if (remoteStackTrace != null) {
			RemoteException cause = new RemoteException("Remote stack trace:\n" + remoteStackTrace);
			Throwable last = e;
			while (last.getCause() != null && last.getCause() != last)
				last = last.getCause();
			last.initCause(cause);
		}
		Parcel.<RuntimeException>sneakyThrow(e);
	}

	@SuppressWarnings("unchecked")
	private static <E extends Throwable> void sneakyThrow(Throwable e) throws E {
		throw (E)e;
	}

	private static final int EX_SECURITY = -1;
	private static final int EX_BAD_PARCELABLE = -2;
	private static final int EX_ILLEGAL_ARGUMENT = -3;
	private static final int EX_NULL_POINTER = -4;
	private static final int EX_ILLEGAL_STATE = -5;
	private static final int EX_NETWORK_MAIN_THREAD = -6;
	private static final int EX_UNSUPPORTED_OPERATION = -7;
	private static final int EX_SERVICE_SPECIFIC = -8;
	private static final int EX_PARCELABLE = -9;

	private Exception createException(int code, String msg) {
		Exception exception = createExceptionOrNull(code, msg);
		return exception != null ? exception : new RuntimeException("Unknown exception code: " + code + " msg " + msg);
	}

	/** @hide */
	public Exception createExceptionOrNull(int code, String msg) {
		switch (code) {
		case EX_PARCELABLE:
			if (readInt() > 0)
				return readParcelable(Parcelable.class.getClassLoader(), java.lang.Exception.class);
			else
				return new RuntimeException(msg + " [missing Parcelable]");
		case EX_SECURITY:
			return new SecurityException(msg);
		case EX_BAD_PARCELABLE:
			return new BadParcelableException(msg);
		case EX_ILLEGAL_ARGUMENT:
			return new IllegalArgumentException(msg);
		case EX_NULL_POINTER:
			return new NullPointerException(msg);
		case EX_ILLEGAL_STATE:
			return new IllegalStateException(msg);
		case EX_NETWORK_MAIN_THREAD:
			return new NetworkOnMainThreadException();
		case EX_UNSUPPORTED_OPERATION:
			return new UnsupportedOperationException(msg);
		case EX_SERVICE_SPECIFIC:
			return new ServiceSpecificException(readInt(), msg);
		default:
			return null;
		}
	}

	public void readException() {
		if (pos >= size)
			return;
		RuntimeException e;
		try {
			e = (RuntimeException)readSerializable();
		} catch (ReflectiveOperationException exception) {
			throw new RuntimeException(exception);
		}
		if (e != null)
			throw e;
	}

	/* like the binders, the descriptors are kept beside the data (the data holds the index), so that they
	 * can be passed to another process of the app (ATLBinderConnection) */
	public void writeFileDescriptor(FileDescriptor fd) {
		if (fd == null) {
			writeInt(-1);
			return;
		}
		if (fds == null)
			fds = new ArrayList<>();
		fds.add(fd);
		writeInt(fds.size() - 1);
		hasFileDescriptors = true;
	}

	/* AOSP android_os_Parcel_readFileDescriptor(): the reader gets its own duplicate */
	public ParcelFileDescriptor readFileDescriptor() {
		int index = readInt();
		if (index < 0 || fds == null || index >= fds.size())
			return null;
		if (fdTaken != null && index < fdTaken.length && !fdTaken[index]) {
			fdTaken[index] = true;
			return new ParcelFileDescriptor(fds.get(index));
		}
		try {
			return ParcelFileDescriptor.dup(fds.get(index));
		} catch (IOException e) {
			throw new RuntimeException(e);
		}
	}

	public boolean hasFileDescriptors() {
		return hasFileDescriptors;
	}

	/* AOSP hasFileDescriptors(offset, length): ATL does not record where a descriptor was written, so any
	 * descriptor in the parcel counts (the range is checked for validity as AOSP does) */
	public boolean hasFileDescriptors(int offset, int length) {
		if (offset < 0 || length < 0 || (long) offset + length > size)
			throw new IllegalArgumentException("Out of bounds");
		return hasFileDescriptors;
	}

	public void writeStrongBinder(IBinder binder) {
		if (binder != null) {
			if (binders == null)
				binders = new ArrayList<>();
			binders.add(binder);
			writeInt(binders.size() - 1);
		} else {
			writeInt(-1);
		}
	}

	public IBinder readStrongBinder() {
		int index = readInt();
		if (index != -1)
			return binders.get(index);
		else
			return null;
	}

	public void writeStrongInterface(IInterface binder) {
		writeStrongBinder(binder == null ? null : binder.asBinder());
	}

	/** @hide the binders and file descriptors the data refers to by index, for ATLBinderConnection */
	public ArrayList<IBinder> atl_getBinders() {
		return binders;
	}

	/** @hide */
	public ArrayList<FileDescriptor> atl_getFileDescriptors() {
		return fds;
	}

	/** @hide a parcel received from another process, which owns the descriptors */
	public void atl_setObjects(ArrayList<IBinder> binders, ArrayList<FileDescriptor> fds) {
		this.binders = binders;
		this.fds = fds;
		hasFileDescriptors = fds != null && !fds.isEmpty();
		fdTaken = fds != null ? new boolean[fds.size()] : null;
	}

	/** @hide the received descriptors nobody read */
	public ArrayList<FileDescriptor> atl_untakenFileDescriptors() {
		ArrayList<FileDescriptor> ret = new ArrayList<>();
		for (int i = 0; fdTaken != null && i < fdTaken.length; i++)
			if (!fdTaken[i])
				ret.add(fds.get(i));
		return ret;
	}

	/** @hide writeFileDescriptor() of a descriptor the parcel closes once it is sent */
	public void atl_writeOwnedFileDescriptor(FileDescriptor fd) {
		writeFileDescriptor(fd);
		if (fdsToClose == null)
			fdsToClose = new ArrayList<>();
		fdsToClose.add(fd);
	}

	/** @hide */
	public ArrayList<FileDescriptor> atl_fileDescriptorsToClose() {
		ArrayList<FileDescriptor> owned = fdsToClose;
		fdsToClose = null;
		return owned;
	}

	public void writeBinderArray(IBinder[] array) {
		int len = array == null ? -1 : array.length;
		writeInt(len);
		for (int i = 0; i < len; i++) {
			writeStrongBinder(array[i]);
		}
	}

	public void readBinderArray(IBinder[] array) {
		int size = readInt();
		if (array.length != size)
			throw new RuntimeException("array length mismatch");
		for (int i = 0; i < size; i++)
			array[i] = readStrongBinder();
	}

	public IBinder[] createBinderArray() {
		int size = readInt();
		if (size == -1)
			return null;
		IBinder[] array = new IBinder[size];
		for (int i = 0; i < size; i++)
			array[i] = readStrongBinder();
		return array;
	}

	public void writeBinderList(List<IBinder> list) {
		int len = list == null ? -1 : list.size();
		writeInt(len);
		for (int i = 0; i < len; i++) {
			writeStrongBinder(list.get(i));
		}
	}

	public void readBinderList(List<IBinder> list) {
		int size = readInt();
		list.clear();
		for (int i = 0; i < size; i++)
			list.add(readStrongBinder());
	}

	public ArrayList<IBinder> createBinderArrayList() {
		int size = readInt();
		if (size == -1)
			return null;
		ArrayList<IBinder> list = new ArrayList<>(size);
		for (int i = 0; i < size; i++)
			list.add(readStrongBinder());
		return list;
	}

	@SuppressWarnings("unchecked")
	public void writeValue(Object value) {
		if (value == null) {
			writeInt(0);
		} else if (value instanceof Byte) {
			writeInt(1);
			writeByte(((Byte)value).byteValue());
		} else if (value instanceof Short) {
			writeInt(2);
			writeShort(((Short)value).shortValue());
		} else if (value instanceof Integer) {
			writeInt(3);
			writeInt(((Integer)value).intValue());
		} else if (value instanceof Long) {
			writeInt(4);
			writeLong(((Long)value).longValue());
		} else if (value instanceof Float) {
			writeInt(5);
			writeFloat(((Float)value).floatValue());
		} else if (value instanceof Double) {
			writeInt(6);
			writeDouble(((Double)value).doubleValue());
		} else if (value instanceof Boolean) {
			writeInt(7);
			writeBoolean(((Boolean)value).booleanValue());
		} else if (value instanceof String) {
			writeInt(8);
			writeString((String)value);
		} else if (value instanceof byte[]) {
			writeInt(9);
			writeByteArray((byte[])value);
		} else if (value instanceof int[]) {
			writeInt(10);
			writeIntArray((int[])value);
		} else if (value instanceof long[]) {
			writeInt(11);
			writeLongArray((long[])value);
		} else if (value instanceof boolean[]) {
			writeInt(12);
			writeBooleanArray((boolean[])value);
		} else if (value instanceof String[]) {
			writeInt(13);
			writeStringArray((String[])value);
		} else if (value instanceof Bundle) {
			writeInt(14);
			writeBundle((Bundle)value);
		} else if (value instanceof PersistableBundle) {
			writeInt(25);
			writePersistableBundle((PersistableBundle)value);
		} else if (value instanceof Parcelable) {
			writeInt(15);
			writeParcelable((Parcelable)value, 0);
		} else if (value instanceof Parcelable[]) {
			writeInt(16);
			writeParcelableArray((Parcelable[])value, 0);
		} else if (value instanceof Object[]) {
			writeInt(17);
			writeArray((Object[])value);
		} else if (value instanceof List) {
			writeInt(18);
			writeList((List<?>)value);
		} else if (value instanceof Map) {
			writeInt(19);
			writeMap((Map<String, ?>)value);
		} else if (value instanceof SparseArray) {
			writeInt(20);
			writeSparseArray((SparseArray<?>)value);
		} else if (value instanceof Binder) {
			writeInt(21);
		} else if (value instanceof Serializable) {
			writeInt(22);
			writeSerializable((Serializable)value);
		} else {
			throw new RuntimeException("Unsupported value type: " + value.getClass().getName());
		}
	}

	public Object readValue(ClassLoader loader) throws ReflectiveOperationException {
		int type;
		switch (type = readInt()) {
			case 0:
				return null;
			case 1:
				return readByte();
			case 2:
				return readShort();
			case 3:
				return readInt();
			case 4:
				return readLong();
			case 5:
				return readFloat();
			case 6:
				return readDouble();
			case 7:
				return readBoolean();
			case 8:
				return readString();
			case 9:
				return createByteArray();
			case 10:
				return createIntArray();
			case 11:
				return createLongArray();
			case 12:
				return createBooleanArray();
			case 13:
				return createStringArray();
			case 14:
				return readBundle(loader);
			case 15:
				return readParcelable(loader);
			case 16:
				return readParcelableArray(loader);
			case 17:
				return readArray(loader);
			case 18:
				return readArrayList(loader);
			case 19:
				return readHashMap(loader);
			case 20:
				return readSparseArray(loader);
			case 21:
				return new Binder();
			case 22:
				return readSerializable();
			case 25:
				return readPersistableBundle(loader);
			default:
				throw new RuntimeException("Unsupported value type: " + type);
		}
	}

	public void setDataPosition(int pos) {
		if (pos < 0) throw new IllegalArgumentException();
		this.pos = pos;
	}

	public int dataPosition() {
		return pos;
	}

	public void setDataSize(int size) {
		if (size < 0) throw new IllegalArgumentException();
		if (size > this.size) {
			setDataCapacity(size);
			Arrays.fill(data, this.size, size, (byte)0);
		}
		this.size = size;
		if (pos > size) pos = size;
		if (size == 0) dropObjects();
	}

	public int dataSize() {
		return size;
	}

	public int dataAvail() {
		return size - pos;
	}

	public void setDataCapacity(int capacity) {
		if (capacity > data.length)
			data = Arrays.copyOf(data, capacity);
	}

	public int dataCapacity() {
		return data.length;
	}

	public void appendFrom(Parcel source, int start, int size) {
		if (start < 0 || size < 0 || start > source.size - size)
			throw new IndexOutOfBoundsException();
		writeBytes(source.data, start, size);
	}

	public byte[] marshall() {
		return Arrays.copyOf(data, size);
	}

	/* AOSP Parcel.marshall(ByteBuffer): the parcel's bytes are put at the buffer's position */
	public void marshall(java.nio.ByteBuffer buffer) {
		if (buffer == null)
			throw new NullPointerException();
		if (buffer.isReadOnly())
			throw new java.nio.ReadOnlyBufferException();
		buffer.put(data, 0, size);
	}

	/* AOSP Parcel.unmarshall(ByteBuffer): the remaining bytes become the parcel, the position moves to the limit */
	public void unmarshall(java.nio.ByteBuffer buffer) {
		if (buffer == null)
			throw new NullPointerException();
		int length = buffer.remaining();
		setDataCapacity(length);
		buffer.get(data, 0, length);
		dropObjects();
		pos = 0;
		size = length;
	}

	public void unmarshall(byte[] bytes, int offset, int length) {
		if (offset < 0 || length < 0 || offset > bytes.length - length)
			throw new IndexOutOfBoundsException();
		setDataCapacity(length);
		System.arraycopy(bytes, offset, data, 0, length);
		dropObjects();
		pos = 0;
		size = length;
	}

	/** @hide Transfer the Binder transport's private receive buffer without another copy. */
	public void atl_takeData(byte[] bytes) {
		dropObjects();
		data = bytes;
		transportBuffer = true;
		pos = 0;
		size = bytes.length;
	}

	/* AOSP Parcel.readValue(ClassLoader, Class) type check: a value of another class is a BadParcelableException */
	private static <T> T checkValueType(Object object, Class<T> clazz) {
		if (object != null && clazz != null && !clazz.isInstance(object)) {
			throw new BadParcelableException("Unparcelled object " + object + " is not an instance of required class "
			                                 + clazz.getName() + " provided in the parameter");
		}
		return (T)object;
	}

	private Object readValueUnchecked(ClassLoader loader) {
		try {
			return readValue(loader);
		} catch (ReflectiveOperationException e) {
			throw new BadParcelableException(e);
		}
	}

	/* The type-safe readers of AOSP Parcel (API 33): same wire format as the untyped ones, plus the type check. */
	public <T> void readList(List<? super T> outVal, ClassLoader loader, Class<T> clazz) {
		java.util.Objects.requireNonNull(clazz);
		int size = readInt();
		outVal.clear();
		for (int i = 0; i < size; i++)
			outVal.add(checkValueType(readValueUnchecked(loader), clazz));
	}

	public <T> ArrayList<T> readArrayList(ClassLoader loader, Class<? extends T> clazz) {
		java.util.Objects.requireNonNull(clazz);
		int size = readInt();
		if (size == -1)
			return null;
		ArrayList<T> list = new ArrayList<>(size);
		for (int i = 0; i < size; i++)
			list.add(checkValueType(readValueUnchecked(loader), clazz));
		return list;
	}

	public <T> T[] readArray(ClassLoader loader, Class<T> clazz) {
		java.util.Objects.requireNonNull(clazz);
		int size = readInt();
		if (size == -1)
			return null;
		T[] array = (T[])java.lang.reflect.Array.newInstance(clazz, size);
		for (int i = 0; i < size; i++)
			array[i] = checkValueType(readValueUnchecked(loader), clazz);
		return array;
	}

	public <K, V> HashMap<K, V> readHashMap(ClassLoader loader, Class<? extends K> clazzKey, Class<? extends V> clazzValue) {
		java.util.Objects.requireNonNull(clazzKey);
		java.util.Objects.requireNonNull(clazzValue);
		int size = readInt();
		if (size == -1)
			return null;
		HashMap<K, V> map = new HashMap<>(size);
		for (int i = 0; i < size; i++) {
			K key = checkValueType(readString(), clazzKey);
			V value = checkValueType(readValueUnchecked(loader), clazzValue);
			map.put(key, value);
		}
		return map;
	}

	public <K, V> void readMap(Map<? super K, ? super V> outVal, ClassLoader loader, Class<K> clazzKey, Class<V> clazzValue) {
		java.util.Objects.requireNonNull(clazzKey);
		java.util.Objects.requireNonNull(clazzValue);
		int size = readInt();
		outVal.clear();
		for (int i = 0; i < size; i++) {
			K key = checkValueType(readString(), clazzKey);
			V value = checkValueType(readValueUnchecked(loader), clazzValue);
			outVal.put(key, value);
		}
	}

	public <T> SparseArray<T> readSparseArray(ClassLoader loader, Class<? extends T> clazz) {
		java.util.Objects.requireNonNull(clazz);
		int size = readInt();
		if (size == -1)
			return null;
		SparseArray<T> array = new SparseArray<>(size);
		for (int i = 0; i < size; i++) {
			int key = readInt();
			array.put(key, checkValueType(readValueUnchecked(loader), clazz));
		}
		return array;
	}

	public <T> T[] readParcelableArray(ClassLoader loader, Class<T> clazz) {
		java.util.Objects.requireNonNull(clazz);
		int size = readInt();
		if (size == -1)
			return null;
		T[] array = (T[])java.lang.reflect.Array.newInstance(clazz, size);
		for (int i = 0; i < size; i++)
			array[i] = readParcelable(loader, clazz);
		return array;
	}

	/* AOSP Parcel.readParcelableList(List, ClassLoader): readParcelableListInternal without a class check */
	public <T extends Parcelable> List<T> readParcelableList(List<T> list, ClassLoader cl) {
		int n = readInt();
		if (n == -1) {
			list.clear();
			return list;
		}
		int i = 0;
		for (; i < n; i++) {
			T item = (T)readParcelable(cl);
			if (i < list.size())
				list.set(i, item);
			else
				list.add(item);
		}
		for (; i < list.size(); i++)
			list.remove(list.size() - 1);
		return list;
	}

	/* AOSP Parcel.enforceNoDataAvail() */
	public void enforceNoDataAvail() {
		final int n = dataAvail();
		if (n > 0) {
			throw new BadParcelableException("Parcel data not fully consumed, unread size: " + n);
		}
	}

	/* AOSP Parcel.setPropagateAllowBlocking(): FLAG_PROPAGATE_ALLOW_BLOCKING only matters to the native binder
	 * driver; ATL's parcels never reach one, so the flag is only kept */
	private boolean propagateAllowBlocking;

	public void setPropagateAllowBlocking() {
		propagateAllowBlocking = true;
	}

	/* AOSP Parcel.writeBlob()/readBlob(): the native blob is a length, then the bytes (inline); ATL stores it the
	 * same way as a byte array */
	public final void writeBlob(byte[] b) {
		writeBlob(b, 0, (b != null) ? b.length : 0);
	}

	public final void writeBlob(byte[] b, int offset, int len) {
		if (b == null) {
			writeInt(-1);
			return;
		}
		if (offset < 0 || len < 0 || offset > b.length - len)
			throw new ArrayIndexOutOfBoundsException();
		writeInt(len);
		writeBytes(b, offset, len);
	}

	public final byte[] readBlob() {
		return createByteArray();
	}

	/* AOSP Parcel.writeSize()/readSize()/writeSizeF()/readSizeF() */
	public final void writeSize(android.util.Size val) {
		writeInt(val.getWidth());
		writeInt(val.getHeight());
	}

	public final android.util.Size readSize() {
		final int width = readInt();
		final int height = readInt();
		return new android.util.Size(width, height);
	}

	public final void writeSizeF(android.util.SizeF val) {
		writeFloat(val.getWidth());
		writeFloat(val.getHeight());
	}

	public final android.util.SizeF readSizeF() {
		final float width = readFloat();
		final float height = readFloat();
		return new android.util.SizeF(width, height);
	}

	/* AOSP Parcel.writeTypedArrayMap()/createTypedArrayMap()/writeTypedSparseArray()/createTypedSparseArray() */
	public <T extends Parcelable> void writeTypedArrayMap(android.util.ArrayMap<String, T> val, int parcelableFlags) {
		if (val == null) {
			writeInt(-1);
			return;
		}
		final int count = val.size();
		writeInt(count);
		for (int i = 0; i < count; i++) {
			writeString(val.keyAt(i));
			writeTypedObject(val.valueAt(i), parcelableFlags);
		}
	}

	public final <T extends Parcelable> android.util.ArrayMap<String, T>
	createTypedArrayMap(Parcelable.Creator<T> creator) {
		final int count = readInt();
		if (count < 0) {
			return null;
		}
		final android.util.ArrayMap<String, T> map = new android.util.ArrayMap<>(count);
		for (int i = 0; i < count; i++) {
			final String key = readString();
			final T value = readTypedObject(creator);
			map.append(key, value);
		}
		return map;
	}

	public final <T extends Parcelable> void writeTypedSparseArray(SparseArray<T> val, int parcelableFlags) {
		if (val == null) {
			writeInt(-1);
			return;
		}
		final int count = val.size();
		writeInt(count);
		for (int i = 0; i < count; i++) {
			writeInt(val.keyAt(i));
			writeTypedObject(val.valueAt(i), parcelableFlags);
		}
	}

	public final <T extends Parcelable> SparseArray<T> createTypedSparseArray(Parcelable.Creator<T> creator) {
		final int count = readInt();
		if (count < 0) {
			return null;
		}
		final SparseArray<T> array = new SparseArray<>(count);
		for (int i = 0; i < count; i++) {
			final int index = readInt();
			final T value = readTypedObject(creator);
			array.append(index, value);
		}
		return array;
	}

	/* AOSP Parcel.writeInterfaceArray()/createInterfaceArray()/readInterfaceArray()/writeInterfaceList()/
	 * createInterfaceArrayList()/readInterfaceList() */
	public final <T extends IInterface> void writeInterfaceArray(T[] val) {
		if (val != null) {
			int N = val.length;
			writeInt(N);
			for (int i = 0; i < N; i++) {
				writeStrongInterface(val[i]);
			}
		} else {
			writeInt(-1);
		}
	}

	public final <T extends IInterface> T[] createInterfaceArray(java.util.function.IntFunction<T[]> newArray,
	                                                             java.util.function.Function<IBinder, T> asInterface) {
		int N = readInt();
		if (N >= 0) {
			T[] val = newArray.apply(N);
			for (int i = 0; i < N; i++) {
				val[i] = asInterface.apply(readStrongBinder());
			}
			return val;
		} else {
			return null;
		}
	}

	public final <T extends IInterface> void readInterfaceArray(T[] val,
	                                                            java.util.function.Function<IBinder, T> asInterface) {
		int N = readInt();
		if (N == val.length) {
			for (int i = 0; i < N; i++) {
				val[i] = asInterface.apply(readStrongBinder());
			}
		} else {
			throw new BadParcelableException("bad array lengths");
		}
	}

	public final <T extends IInterface> void writeInterfaceList(List<T> val) {
		if (val == null) {
			writeInt(-1);
			return;
		}
		int N = val.size();
		writeInt(N);
		for (int i = 0; i < N; i++) {
			writeStrongInterface(val.get(i));
		}
	}

	public final <T extends IInterface> ArrayList<T>
	createInterfaceArrayList(java.util.function.Function<IBinder, T> asInterface) {
		int N = readInt();
		if (N < 0) {
			return null;
		}
		ArrayList<T> l = new ArrayList<T>(N);
		while (N > 0) {
			l.add(asInterface.apply(readStrongBinder()));
			N--;
		}
		return l;
	}

	public final <T extends IInterface> void readInterfaceList(List<T> list,
	                                                           java.util.function.Function<IBinder, T> asInterface) {
		int M = list.size();
		int N = readInt();
		int i = 0;
		for (; i < M && i < N; i++) {
			list.set(i, asInterface.apply(readStrongBinder()));
		}
		for (; i < N; i++) {
			list.add(asInterface.apply(readStrongBinder()));
		}
		for (; i < M; i++) {
			list.remove(N);
		}
	}

	/* AOSP Parcel.writeFixedArray()/readFixedArray()/createFixedArray(): fixed-size (possibly multi-dimensional)
	 * arrays; the memory-limit check of createFixedArray() is not taken over */
	public <T> void writeFixedArray(T val, int parcelableFlags, int... dimensions) {
		if (val == null) {
			writeInt(-1);
			return;
		}
		writeFixedArrayInternal(val, parcelableFlags, 0, dimensions);
	}

	private <T> void writeFixedArrayInternal(T val, int parcelableFlags, int index, int[] dimensions) {
		if (index >= dimensions.length) {
			throw new BadParcelableException("Array has more dimensions than expected: " + dimensions.length);
		}
		int length = dimensions[index];
		if (val == null) {
			throw new BadParcelableException("Non-null array shouldn't have a null array.");
		}
		if (!val.getClass().isArray()) {
			throw new BadParcelableException("Not an array: " + val);
		}
		if (java.lang.reflect.Array.getLength(val) != length) {
			throw new BadParcelableException("bad length: expected " + length + ", but got " +
			                                 java.lang.reflect.Array.getLength(val));
		}
		final Class<?> componentType = val.getClass().getComponentType();
		if (!componentType.isArray() && index + 1 != dimensions.length) {
			throw new BadParcelableException("Array has fewer dimensions than expected: " + dimensions.length);
		}
		if (componentType == boolean.class) {
			writeBooleanArray((boolean[])val);
		} else if (componentType == byte.class) {
			writeByteArray((byte[])val);
		} else if (componentType == char.class) {
			writeCharArray((char[])val);
		} else if (componentType == int.class) {
			writeIntArray((int[])val);
		} else if (componentType == long.class) {
			writeLongArray((long[])val);
		} else if (componentType == float.class) {
			writeFloatArray((float[])val);
		} else if (componentType == double.class) {
			writeDoubleArray((double[])val);
		} else if (componentType == IBinder.class) {
			writeBinderArray((IBinder[])val);
		} else if (IInterface.class.isAssignableFrom(componentType)) {
			writeInterfaceArray((IInterface[])val);
		} else if (Parcelable.class.isAssignableFrom(componentType)) {
			writeTypedArray((Parcelable[])val, parcelableFlags);
		} else if (componentType.isArray()) {
			writeInt(length);
			for (int i = 0; i < length; i++) {
				writeFixedArrayInternal(java.lang.reflect.Array.get(val, i), parcelableFlags, index + 1, dimensions);
			}
		} else {
			throw new BadParcelableException("unknown type for fixed-size array: " + componentType);
		}
	}

	public <T> void readFixedArray(T val) {
		Class<?> componentType = val.getClass().getComponentType();
		if (componentType == boolean.class) {
			readBooleanArray((boolean[])val);
		} else if (componentType == byte.class) {
			readByteArray((byte[])val);
		} else if (componentType == char.class) {
			readCharArray((char[])val);
		} else if (componentType == int.class) {
			readIntArray((int[])val);
		} else if (componentType == long.class) {
			readLongArray((long[])val);
		} else if (componentType == float.class) {
			readFloatArray((float[])val);
		} else if (componentType == double.class) {
			readDoubleArray((double[])val);
		} else if (componentType == IBinder.class) {
			readBinderArray((IBinder[])val);
		} else if (componentType.isArray()) {
			int length = readInt();
			if (length != java.lang.reflect.Array.getLength(val)) {
				throw new BadParcelableException("Bad length: expected " + java.lang.reflect.Array.getLength(val) +
				                                 ", but got " + length);
			}
			for (int i = 0; i < length; i++) {
				readFixedArray(java.lang.reflect.Array.get(val, i));
			}
		} else {
			throw new BadParcelableException("Unknown type for fixed-size array: " + componentType);
		}
	}

	public <T, S extends IInterface> void readFixedArray(T val, java.util.function.Function<IBinder, S> asInterface) {
		Class<?> componentType = val.getClass().getComponentType();
		if (IInterface.class.isAssignableFrom(componentType)) {
			readInterfaceArray((S[])val, asInterface);
		} else if (componentType.isArray()) {
			int length = readInt();
			if (length != java.lang.reflect.Array.getLength(val)) {
				throw new BadParcelableException("Bad length: expected " + java.lang.reflect.Array.getLength(val) +
				                                 ", but got " + length);
			}
			for (int i = 0; i < length; i++) {
				readFixedArray(java.lang.reflect.Array.get(val, i), asInterface);
			}
		} else {
			throw new BadParcelableException("Unknown type for fixed-size array: " + componentType);
		}
	}

	public <T, S extends Parcelable> void readFixedArray(T val, Parcelable.Creator<S> c) {
		Class<?> componentType = val.getClass().getComponentType();
		if (Parcelable.class.isAssignableFrom(componentType)) {
			readTypedArray((S[])val, c);
		} else if (componentType.isArray()) {
			int length = readInt();
			if (length != java.lang.reflect.Array.getLength(val)) {
				throw new BadParcelableException("Bad length: expected " + java.lang.reflect.Array.getLength(val) +
				                                 ", but got " + length);
			}
			for (int i = 0; i < length; i++) {
				readFixedArray(java.lang.reflect.Array.get(val, i), c);
			}
		} else {
			throw new BadParcelableException("Unknown type for fixed-size array: " + componentType);
		}
	}

	private void ensureClassHasExpectedDimensions(Class<?> cls, int numDimension) {
		if (numDimension <= 0) {
			throw new BadParcelableException("Fixed-size array should have dimensions.");
		}
		for (int i = 0; i < numDimension; i++) {
			if (!cls.isArray()) {
				throw new BadParcelableException("Array has fewer dimensions than expected: " + numDimension);
			}
			cls = cls.getComponentType();
		}
		if (cls.isArray()) {
			throw new BadParcelableException("Array has more dimensions than expected: " + numDimension);
		}
	}

	/* the nested part shared by the three createFixedArray(): the innermost class, checked length, new array */
	private Class<?> fixedArrayInnermost(Class<?> componentType, int[] dimensions) {
		int length = readInt();
		if (length < 0) {
			return null;
		}
		if (length != dimensions[0]) {
			throw new BadParcelableException("Bad length: expected " + dimensions[0] + ", but got " + length);
		}
		Class<?> innermost = componentType.getComponentType();
		while (innermost.isArray()) {
			innermost = innermost.getComponentType();
		}
		return innermost;
	}

	public <T> T createFixedArray(Class<T> cls, int... dimensions) {
		ensureClassHasExpectedDimensions(cls, dimensions.length);

		T val = null;
		final Class<?> componentType = cls.getComponentType();
		if (componentType == boolean.class) {
			val = (T)createBooleanArray();
		} else if (componentType == byte.class) {
			val = (T)createByteArray();
		} else if (componentType == char.class) {
			val = (T)createCharArray();
		} else if (componentType == int.class) {
			val = (T)createIntArray();
		} else if (componentType == long.class) {
			val = (T)createLongArray();
		} else if (componentType == float.class) {
			val = (T)createFloatArray();
		} else if (componentType == double.class) {
			val = (T)createDoubleArray();
		} else if (componentType == IBinder.class) {
			val = (T)createBinderArray();
		} else if (componentType.isArray()) {
			Class<?> innermost = fixedArrayInnermost(componentType, dimensions);
			if (innermost == null)
				return null;
			val = (T)java.lang.reflect.Array.newInstance(innermost, dimensions);
			for (int i = 0; i < dimensions[0]; i++) {
				readFixedArray(java.lang.reflect.Array.get(val, i));
			}
			return val;
		} else {
			throw new BadParcelableException("Unknown type for fixed-size array: " + componentType);
		}

		if (val != null && java.lang.reflect.Array.getLength(val) != dimensions[0]) {
			throw new BadParcelableException("Bad length: expected " + dimensions[0] + ", but got " +
			                                 java.lang.reflect.Array.getLength(val));
		}
		return val;
	}

	public <T, S extends IInterface> T createFixedArray(Class<T> cls, java.util.function.Function<IBinder, S> asInterface,
	                                                    int... dimensions) {
		ensureClassHasExpectedDimensions(cls, dimensions.length);

		T val = null;
		final Class<?> componentType = cls.getComponentType();
		if (IInterface.class.isAssignableFrom(componentType)) {
			val = (T)createInterfaceArray(n -> (S[])java.lang.reflect.Array.newInstance(componentType, n), asInterface);
		} else if (componentType.isArray()) {
			Class<?> innermost = fixedArrayInnermost(componentType, dimensions);
			if (innermost == null)
				return null;
			val = (T)java.lang.reflect.Array.newInstance(innermost, dimensions);
			for (int i = 0; i < dimensions[0]; i++) {
				readFixedArray(java.lang.reflect.Array.get(val, i), asInterface);
			}
			return val;
		} else {
			throw new BadParcelableException("Unknown type for fixed-size array: " + componentType);
		}

		if (val != null && java.lang.reflect.Array.getLength(val) != dimensions[0]) {
			throw new BadParcelableException("Bad length: expected " + dimensions[0] + ", but got " +
			                                 java.lang.reflect.Array.getLength(val));
		}
		return val;
	}

	public <T, S extends Parcelable> T createFixedArray(Class<T> cls, Parcelable.Creator<S> c, int... dimensions) {
		ensureClassHasExpectedDimensions(cls, dimensions.length);

		T val = null;
		final Class<?> componentType = cls.getComponentType();
		if (Parcelable.class.isAssignableFrom(componentType)) {
			val = (T)createTypedArray(c);
		} else if (componentType.isArray()) {
			Class<?> innermost = fixedArrayInnermost(componentType, dimensions);
			if (innermost == null)
				return null;
			val = (T)java.lang.reflect.Array.newInstance(innermost, dimensions);
			for (int i = 0; i < dimensions[0]; i++) {
				readFixedArray(java.lang.reflect.Array.get(val, i), c);
			}
			return val;
		} else {
			throw new BadParcelableException("Unknown type for fixed-size array: " + componentType);
		}

		if (val != null && java.lang.reflect.Array.getLength(val) != dimensions[0]) {
			throw new BadParcelableException("Bad length: expected " + dimensions[0] + ", but got " +
			                                 java.lang.reflect.Array.getLength(val));
		}
		return val;
	}
}
