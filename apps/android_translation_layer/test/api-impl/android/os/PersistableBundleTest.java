/*
 * Host test for PersistableBundle and Parcel.writePersistableBundle / readPersistableBundle (android-14):
 * a round trip of every permitted value type through a Parcel, null, nesting in writeValue / writeParcelable,
 * copies, the conversion from a Bundle and the length limit. Pure Java, no native code. From the build dir:
 *   javac -source 8 -target 8 -bootclasspath $PREFIX/lib64/java/core-all_classes.jar \
 *     -cp api-impl.jar:$PREFIX/lib64/java/core-junit_classes.jar -d t ../test/api-impl/android/os/PersistableBundleTest.java
 *   dx --dex --output=t.jar t
 *   dalvikvm -Xbootclasspath/a:t.jar:api-impl.jar junit.textui.TestRunner android.os.PersistableBundleTest
 */
package android.os;

import java.util.Arrays;
import junit.framework.TestCase;

public class PersistableBundleTest extends TestCase {
	public void testDeepCopyOwnsArrayStorage() {
		PersistableBundle source = new PersistableBundle();
		source.putIntArray("ints", new int[]{42});
		source.putLongArray("longs", new long[]{17});
		source.putDoubleArray("doubles", new double[]{1.25});
		source.putBooleanArray("booleans", new boolean[]{true});
		source.putStringArray("strings", new String[]{"item"});
		PersistableBundle parent = new PersistableBundle();
		parent.putPersistableBundle("child", source);
		PersistableBundle copy = parent.deepCopy().getPersistableBundle("child");
		source.getIntArray("ints")[0] = 0;
		source.getLongArray("longs")[0] = 0;
		source.getDoubleArray("doubles")[0] = 0;
		source.getBooleanArray("booleans")[0] = false;
		source.getStringArray("strings")[0] = null;
		assertEquals(42, copy.getIntArray("ints")[0]);
		assertEquals(17L, copy.getLongArray("longs")[0]);
		assertEquals(1.25, copy.getDoubleArray("doubles")[0], 0.0);
		assertTrue(copy.getBooleanArray("booleans")[0]);
		assertEquals("item", copy.getStringArray("strings")[0]);
		assertSame(source.getIntArray("ints"), new PersistableBundle(source).getIntArray("ints"));

		Bundle bundle = new Bundle();
		bundle.putByteArray("bytes", new byte[]{7});
		bundle.putShortArray("shorts", new short[]{8});
		bundle.putCharArray("chars", new char[]{'a'});
		bundle.putFloatArray("floats", new float[]{0.5f});
		bundle.putParcelableArray("objects", new Parcelable[]{parent});
		Bundle deep = bundle.deepCopy();
		assertNotSame(bundle.getByteArray("bytes"), deep.getByteArray("bytes"));
		assertNotSame(bundle.getShortArray("shorts"), deep.getShortArray("shorts"));
		assertNotSame(bundle.getCharArray("chars"), deep.getCharArray("chars"));
		assertNotSame(bundle.getFloatArray("floats"), deep.getFloatArray("floats"));
		assertNotSame(bundle.getParcelableArray("objects"), deep.getParcelableArray("objects"));
		assertSame(parent, deep.getParcelableArray("objects")[0]);
	}


	private static void check(boolean b, String m) {
		assertTrue(m, b);
	}

	public void testParcelRoundTrip() throws Exception {
	PersistableBundle in=new PersistableBundle(); in.putInt("i",3); in.putLong("l",4L); in.putDouble("d",1.5); in.putString("s","x"); in.putString("n",null);
		in.putBoolean("b",true); in.putIntArray("ia",new int[]{1,2}); in.putLongArray("la",new long[]{5L}); in.putDoubleArray("da",new double[]{2.5,3.5});
		in.putStringArray("sa",new String[]{"p","q"}); in.putBooleanArray("ba",new boolean[]{true,false});
		PersistableBundle sub=PersistableBundle.forPair("k","v"); in.putPersistableBundle("sub",sub);
		Parcel p=Parcel.obtain(); p.writePersistableBundle(in); p.writePersistableBundle(null); p.writeValue(in); p.writeParcelable(in,0);
		p.setDataPosition(0);
		PersistableBundle o=p.readPersistableBundle(); check(o!=null,"nn");
		check(o.getInt("i")==3&&o.getLong("l")==4L&&o.getDouble("d")==1.5&&"x".equals(o.getString("s"))&&o.containsKey("n")&&o.getString("n")==null,"scalars");
		check(o.getBoolean("b"),"bool"); check(Arrays.equals(o.getIntArray("ia"),new int[]{1,2}),"ia"); check(Arrays.equals(o.getLongArray("la"),new long[]{5L}),"la");
		check(Arrays.equals(o.getDoubleArray("da"),new double[]{2.5,3.5}),"da"); check(Arrays.equals(o.getStringArray("sa"),new String[]{"p","q"}),"sa");
		check(Arrays.equals(o.getBooleanArray("ba"),new boolean[]{true,false}),"ba");
		check("v".equals(o.getPersistableBundle("sub").getString("k")),"sub"); check(o.size()==in.size(),"size");
		check(p.readPersistableBundle()==null,"null");
		Object v=p.readValue(null); check(v instanceof PersistableBundle&&((PersistableBundle)v).getInt("i")==3,"value");
		Object pa=p.readParcelable(ClassLoader.getSystemClassLoader()); check(pa instanceof PersistableBundle&&((PersistableBundle)pa).getInt("i")==3,"parcelable");
		check(p.dataAvail()==0,"avail "+p.dataAvail());
		PersistableBundle dc=in.deepCopy(); check(dc.getPersistableBundle("sub")!=sub,"deep"); check(((PersistableBundle)in.clone()).getPersistableBundle("sub")==sub,"shallow");
		Bundle bb=new Bundle(); bb.putInt("x",1); Bundle nb=new Bundle(); nb.putString("y","z"); bb.putBundle("nb",nb);
		PersistableBundle fb=new PersistableBundle(bb); check(fb.getInt("x")==1&&fb.getPersistableBundle("nb").getString("y").equals("z"),"fromBundle");
		bb.putFloat("bad", 1f); try{ new PersistableBundle(bb); check(false,"noexc"); }catch(IllegalArgumentException e){}
		check(PersistableBundle.EMPTY.isEmpty(),"empty"); check(in.isBundleContentsWithinLengthLimit(10),"lim"); check(!in.isBundleContentsWithinLengthLimit(0),"lim0");
}
}
