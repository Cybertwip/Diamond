// SPDX-License-Identifier: GPL-3.0-only
package android.content.res;

import android.content.pm.ActivityInfo;
import android.content.res.loader.ResourcesLoader;
import android.content.res.loader.ResourcesProvider;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.Drawable;
import android.util.TypedValue;
import java.lang.reflect.Field;
import java.util.Arrays;
import java.util.Collections;
import junit.framework.TestCase;

public class ResourceLifecycleTest extends TestCase {
	@Override protected void setUp() {
		String library = System.getProperty("atl.activity.native");
		if (library != null) System.load(library);
	}

	public void testSourceIdOnFreshAndCachedParsers() throws Exception {
		Resources resources = Resources.getSystem();
		resources.flushLayoutCache();
		int layout = android.R.layout.simple_list_item_1;
		try (XmlResourceParser first = resources.getLayout(layout);
		     XmlResourceParser second = resources.getLayout(layout)) {
			assertNotSame(first, second);
			assertEquals(layout, Resources.getAttributeSetSourceResId(first));
			assertEquals(layout, Resources.getAttributeSetSourceResId(second));
		}
		try (XmlResourceParser direct = resources.getAssets().openXmlResourceParser("AndroidManifest.xml")) {
			assertEquals(Resources.ID_NULL, Resources.getAttributeSetSourceResId(direct));
		}
		assertEquals(Resources.ID_NULL, Resources.getAttributeSetSourceResId(null));
	}

	private static void checkCache(ThemedResourceCache<Drawable.ConstantState> cache) {
		ColorDrawable drawable = new ColorDrawable(0xff010203);
		drawable.setChangingConfigurations(ActivityInfo.CONFIG_ORIENTATION);
		Drawable.ConstantState state = drawable.getConstantState();
		long id = Long.MIN_VALUE;
		cache.put(id, null, state);
		cache.onConfigurationChange(ActivityInfo.CONFIG_KEYBOARD);
		assertSame(state, cache.get(id, null));
		cache.onConfigurationChange(ActivityInfo.CONFIG_ORIENTATION);
		assertNull(cache.get(id, null));
		cache.put(id, null, state, false);
		cache.onConfigurationChange(ActivityInfo.CONFIG_FONT_SCALE);
		assertNull(cache.get(id, null));
	}

	@SuppressWarnings("unchecked")
	public void testConfigurationInvalidatesBothDrawableCaches() throws Exception {
		Resources resources = new Resources(getClass().getClassLoader());
		Field internal = Resources.class.getDeclaredField("mDrawableCacheInternal");
		internal.setAccessible(true);
		checkCache((ThemedResourceCache<Drawable.ConstantState>)internal.get(resources));
		checkCache(resources.mColorDrawableCache);
	}

	private static boolean floating(Resources.Theme theme) {
		TypedValue value = new TypedValue();
		assertTrue(theme.resolveAttribute(android.R.attr.windowIsFloating, value, true));
		return value.data != 0;
	}

	public void testThemeRebaseReplaysStylesAndForceWithoutDuplicatingKey() throws Exception {
		Resources resources = Resources.getSystem();
		Resources.Theme source = resources.newTheme();
		source.applyStyle(android.R.style.Theme, true);
		source.applyStyle(android.R.style.Theme_Dialog, false);
		Resources.Theme theme = resources.newTheme();
		theme.setTo(source);
		assertFalse(floating(theme));

		// Simulate stale native attributes without modifying the recorded styles.
		Field handle = Resources.Theme.class.getDeclaredField("theme");
		handle.setAccessible(true);
		resources.getAssets().applyThemeStyle(handle.getLong(theme), android.R.style.Theme_Dialog, true);
		assertTrue(floating(theme));
		theme.rebase();
		assertFalse(floating(theme));
		assertEquals(source.getKey(), theme.getKey());
		theme.applyStyle(android.R.style.Theme_Dialog, true);
		theme.rebase();
		assertTrue(floating(theme));
		assertEquals(3, theme.getKey().mCount);
		assertEquals(2, source.getKey().mCount);
	}

	public void testProviderOwnershipAndAtomicReplacement() {
		ResourcesLoader a = new ResourcesLoader();
		ResourcesLoader b = new ResourcesLoader();
		ResourcesProvider shared = ResourcesProvider.empty(null);
		ResourcesProvider closed = ResourcesProvider.empty(null);
		ResourcesProvider unused = ResourcesProvider.empty(null);
		closed.close();
		closed.close();
		a.addProvider(shared);
		a.addProvider(shared);
		b.setProviders(Collections.singletonList(shared));
		assertEquals(1, a.getProviders().size());
		a.removeProvider(shared);
		a.removeProvider(shared);
		try {
			shared.close();
			fail();
		} catch (IllegalStateException expected) {}
		try {
			b.setProviders(Arrays.asList(unused, closed));
			fail();
		} catch (IllegalStateException expected) {}
		assertEquals(Collections.singletonList(shared), b.getProviders());
		unused.close();
		b.clearProviders();
		shared.close();
		try {
			a.addProvider(shared);
			fail();
		} catch (IllegalStateException expected) {}
		assertTrue(a.getProviders().isEmpty());
	}
}
