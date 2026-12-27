// SPDX-License-Identifier: GPL-3.0-only
package android.atl;

import java.io.File;
import junit.framework.TestCase;

public class InstalledSplitTest extends TestCase {
	public void testClassPathIncludesOnlyOrderedPackageSplits() throws Exception {
		File base = File.createTempFile("split", ".apk");
		File dir = new File(base.getParent(), base.getName().replace(".apk", ".splits"));
		try {
			assertEquals(base.getPath(), ATLLoadedAppManager.installedClassPath(base));
			assertTrue(dir.mkdir());
			File z = new File(dir, "config.xxhdpi.apk"), a = new File(dir, "config.en.apk");
			assertTrue(z.createNewFile());
			assertTrue(a.createNewFile());
			assertTrue(new File(dir, "data.txt").createNewFile());
			assertTrue(new File(dir, "x:y.apk").createNewFile());
			assertTrue(new File(dir, "folder.apk").mkdir());
			assertEquals(base + File.pathSeparator + a + File.pathSeparator + z,
			             ATLLoadedAppManager.installedClassPath(base));
		} finally {
			if (dir.isDirectory())
				for (File child : dir.listFiles()) child.delete();
			dir.delete();
			base.delete();
		}
	}
}
