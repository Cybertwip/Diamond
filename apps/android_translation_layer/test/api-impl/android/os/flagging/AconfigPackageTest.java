// SPDX-License-Identifier: GPL-3.0-only
package android.os.flagging;

import java.io.File;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Arrays;
import junit.framework.TestCase;

public class AconfigPackageTest extends TestCase {
	private File root;
	private File maps;
	private File boot;

	@Override protected void setUp() throws Exception {
		root = Files.createTempDirectory("aconfig").toFile();
		maps = new File(root, "maps");
		boot = new File(root, "boot");
		assertTrue(maps.mkdir());
		assertTrue(boot.mkdir());
	}

	@Override protected void tearDown() throws Exception {
		for (File dir : new File[]{maps, boot}) {
			for (File entry : dir.listFiles()) Files.delete(entry.toPath());
			Files.delete(dir.toPath());
		}
		Files.delete(root.toPath());
	}

	private static ByteBuffer text(ByteBuffer b, String name) {
		byte[] value = name.getBytes(StandardCharsets.UTF_8);
		return b.putInt(value.length).put(value);
	}

	private static ByteBuffer header(int version, int type, int count) {
		ByteBuffer b = ByteBuffer.allocate(256).order(ByteOrder.LITTLE_ENDIAN);
		text(b.putInt(version), "test").put((byte)type).putInt(0).putInt(count);
		if (type != 2) {
			int buckets = b.position() + 8;
			b.putInt(buckets).putInt(buckets + 4).putInt(buckets + 4);
		} else {
			b.putInt(b.position() + 4);
		}
		return b;
	}

	private static void save(File path, ByteBuffer b) throws Exception {
		b.putInt(13, b.position());
		Files.write(path.toPath(), Arrays.copyOf(b.array(), b.position()));
	}

	public void testBothMapVersionsAndPackageOffset() throws Exception {
		for (int version : new int[]{1, 2}) {
			ByteBuffer packages = header(version, 0, 1);
			text(packages, "org.example.flags").putInt(17);
			if (version == 2) packages.putLong(278L);
			save(new File(maps, "test.package.map"), packages.putInt(1).putInt(0));
			ByteBuffer flags = header(version, 1, 2);
			text(flags.putInt(17), "first").putShort((short)0).putShort((short)0).putInt(0);
			text(flags.putInt(17), "second").putShort((short)2).putShort((short)1).putInt(0);
			save(new File(maps, "test.flag.map"), flags);
			save(new File(boot, "test.val"), header(version, 2, 3).put(new byte[]{1, 0, 1}));
			AconfigPackage pkg = AconfigPackage.load(root, "org.example.flags");
			assertFalse(pkg.getBooleanFlagValue("first", true));
			assertTrue(pkg.getBooleanFlagValueInternal("second", false));
			assertTrue(pkg.getBooleanFlagValue("unknown", true));
			assertFalse(pkg.getBooleanFlagValueInternal("unknown", false));
		}
	}

	public void testMissingOrTruncatedStorage() throws Exception {
		Files.write(new File(maps, "bad.package.map").toPath(), new byte[]{1, 0});
		try {
			AconfigPackage.load(root, "org.example.missing");
			fail();
		} catch (AconfigStorageReadException expected) {
			assertEquals(AconfigStorageReadException.ERROR_PACKAGE_NOT_FOUND, expected.getErrorCode());
		}
	}
}
