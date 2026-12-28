// SPDX-License-Identifier: GPL-3.0-only
package android.app;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.Resources;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Rect;
import android.graphics.drawable.BitmapDrawable;
import android.graphics.drawable.Drawable;
import android.net.Uri;
import android.os.Handler;
import android.os.IBinder;
import android.os.Bundle;
import android.service.wallpaper.WallpaperService.Engine;
import android.view.WindowInsets;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.lang.ref.WeakReference;
import java.util.IdentityHashMap;
import java.util.Map;
import java.util.Objects;

/** The desktop portal permits writes with user consent. Only images submitted by this
 * process and accepted by the portal can be read back. Never read other users' wallpapers. */
public class WallpaperManager {
	public static final int FLAG_SYSTEM = 1;
	public static final int FLAG_LOCK = 2;
	private static final int BOTH = FLAG_SYSTEM | FLAG_LOCK;
	public static final String ACTION_CROP_AND_SET_WALLPAPER = "android.service.wallpaper.CROP_AND_SET_WALLPAPER";

	interface Portal {
		boolean supported();
		boolean offer(byte[] png, int which, Runnable accepted);
	}

	private static native boolean nativeSupported();
	private static native boolean nativeOffer(byte[] png, int which, Runnable accepted);

	private static final class DesktopPortal implements Portal {
		public boolean supported() { return nativeSupported(); }
		public boolean offer(byte[] png, int which, Runnable accepted) { return nativeOffer(png, which, accepted); }
	}

	private static final class Image {
		final int id, resource;
		final byte[] png;
		WeakReference<Bitmap> decoded;
		WallpaperColors colors;

		Image(int id, int resource, byte[] png) {
			this.id = id;
			this.resource = resource;
			this.png = png;
		}

		synchronized Bitmap bitmap() {
			Bitmap b = decoded == null ? null : decoded.get();
			if (b == null || b.isRecycled()) {
				b = BitmapFactory.decodeByteArray(png, 0, png.length);
				decoded = new WeakReference<>(b);
			}
			return b;
		}

		synchronized WallpaperColors colors() {
			if (colors == null) {
				Bitmap b = bitmap();
				if (b != null) colors = WallpaperColors.fromBitmap(b);
			}
			return colors;
		}

		synchronized void forget() { decoded = null; colors = null; }
	}

	private final Context context;
	private final Portal portal;
	private final Map<OnColorsChangedListener, Handler> listeners = new IdentityHashMap<>();
	private volatile Image home, lock;
	private volatile int width, height;
	private int nextId;

	public WallpaperManager() { this(null); }
	WallpaperManager(Context context) { this(context, new DesktopPortal()); }

	WallpaperManager(Context context, Portal portal) {
		this.context = context;
		this.portal = portal;
	}

	public static WallpaperManager getInstance(Context context) {
		return (WallpaperManager)context.getSystemService(Context.WALLPAPER_SERVICE);
	}

	private static void check(int which, boolean both) {
		if (which != FLAG_SYSTEM && which != FLAG_LOCK && !(both && which == BOTH))
			throw new IllegalArgumentException("which");
	}

	private Image image(int which) {
		check(which, false);
		return which == FLAG_SYSTEM ? home : lock;
	}

	private Resources resources() {
		return context == null ? Resources.getSystem() : context.getResources();
	}

	public void setBitmap(Bitmap bitmap) throws IOException { setBitmap(bitmap, null, true); }

	public int setBitmap(Bitmap fullImage, Rect crop, boolean allowBackup) throws IOException {
		return setBitmap(fullImage, crop, allowBackup, BOTH);
	}

	public int setBitmap(Bitmap fullImage, Rect crop, boolean allowBackup, int which) throws IOException {
		check(which, true);
		if (fullImage == null || fullImage.isRecycled()) throw new IllegalArgumentException("bitmap");
		if (crop == null) return offer(fullImage, 0, which, false);
		if (crop.isEmpty() || crop.left < 0 || crop.top < 0
		    || crop.right > fullImage.getWidth() || crop.bottom > fullImage.getHeight())
			throw new IllegalArgumentException("visibleCropHint");
		Bitmap region = Bitmap.createBitmap(fullImage, crop.left, crop.top, crop.width(), crop.height());
		try { return offer(region, 0, which, false); }
		finally { if (region != fullImage) region.recycle(); }
	}

	private int offer(Bitmap bitmap, int resource, int which, boolean clear) throws IOException {
		if (!isSetWallpaperAllowed()) return 0;
		ByteArrayOutputStream stream = new ByteArrayOutputStream();
		if (!bitmap.compress(Bitmap.CompressFormat.PNG, 100, stream)) throw new IOException("PNG");
		int id;
		synchronized (this) { id = ++nextId; }
		Image image = new Image(id, resource, stream.toByteArray());
		return portal.offer(image.png, which, () -> commit(clear ? null : image, which)) ? id : 0;
	}

	private void commit(Image image, int which) {
		Map<OnColorsChangedListener, Handler> pending;
		synchronized (this) {
			if ((which & FLAG_SYSTEM) != 0) home = image;
			if ((which & FLAG_LOCK) != 0) lock = image;
			if (listeners.isEmpty()) return;
			pending = new IdentityHashMap<>(listeners);
		}
		for (Map.Entry<OnColorsChangedListener, Handler> entry : pending.entrySet()) {
			OnColorsChangedListener listener = entry.getKey();
			Handler handler = entry.getValue();
			handler.post(() -> {
				synchronized (WallpaperManager.this) {
					if (listeners.get(listener) != handler) return;
				}
				listener.onColorsChanged(image == null ? null : image.colors(), which);
			});
		}
	}

	public WallpaperColors getWallpaperColors(int which) {
		Image image = image(which);
		return image == null ? null : image.colors();
	}

	public interface OnColorsChangedListener {
		void onColorsChanged(WallpaperColors colors, int which);
	}

	public synchronized void addOnColorsChangedListener(OnColorsChangedListener listener, Handler handler) {
		listeners.put(Objects.requireNonNull(listener), handler == null ? new Handler(Looper.getMainLooper()) : handler);
	}

	public synchronized void removeOnColorsChangedListener(OnColorsChangedListener listener) {
		listeners.remove(listener);
	}

	public Drawable getDrawable() { return getDrawable(FLAG_SYSTEM); }
	public Drawable getDrawable(int which) {
		Drawable current = peekDrawable(which);
		return current != null ? current : getBuiltInDrawable(which);
	}
	public Drawable peekDrawable() { return peekDrawable(FLAG_SYSTEM); }
	public Drawable peekDrawable(int which) {
		Image image = image(which);
		Bitmap b = image == null ? null : image.bitmap();
		return b == null ? null : new BitmapDrawable(resources(), b);
	}
	public Drawable getFastDrawable() { return getFastDrawable(FLAG_SYSTEM); }
	public Drawable getFastDrawable(int which) { return getDrawable(which); }
	public Drawable peekFastDrawable() { return peekFastDrawable(FLAG_SYSTEM); }
	public Drawable peekFastDrawable(int which) { return peekDrawable(which); }

	public Drawable getBuiltInDrawable() { return getBuiltInDrawable(FLAG_SYSTEM); }
	public Drawable getBuiltInDrawable(int which) { return getBuiltInDrawable(0, 0, true, .5f, .5f, which); }
	public Drawable getBuiltInDrawable(int w, int h, boolean fit, float x, float y) {
		return getBuiltInDrawable(w, h, fit, x, y, FLAG_SYSTEM);
	}

	public Drawable getBuiltInDrawable(int w, int h, boolean fit, float x, float y, int which) {
		check(which, false);
		Resources system = Resources.getSystem();
		int id = system.getIdentifier(which == FLAG_SYSTEM ? "default_wallpaper" : "default_lock_wallpaper", "drawable", "android");
		if (id == 0) return null;
		Bitmap b = BitmapFactory.decodeResource(system, id);
		if (b == null) return null;
		if (w > 0 && h > 0) {
			w = Math.min(w, b.getWidth());
			h = Math.min(h, b.getHeight());
			float scale = fit ? Math.min((float)b.getWidth() / w, (float)b.getHeight() / h) : 1;
			int cw = Math.min(b.getWidth(), Math.round(w * scale));
			int ch = Math.min(b.getHeight(), Math.round(h * scale));
			int left = Math.round((b.getWidth() - cw) * Math.max(0, Math.min(x, 1)));
			int top = Math.round((b.getHeight() - ch) * Math.max(0, Math.min(y, 1)));
			Bitmap cropped = Bitmap.createBitmap(b, left, top, cw, ch);
			b = Bitmap.createScaledBitmap(cropped, w, h, true);
		}
		return new BitmapDrawable(resources(), b);
	}

	public int getDesiredMinimumWidth() { return width > 0 ? width : resources().getDisplayMetrics().widthPixels; }
	public int getDesiredMinimumHeight() { return height > 0 ? height : resources().getDisplayMetrics().heightPixels; }

	public boolean isWallpaperSupported() { return portal.supported(); }
	public boolean isSetWallpaperAllowed() {
		return !PackageManager.deniedByUser("android.permission.SET_WALLPAPER") && isWallpaperSupported();
	}

	public void clear() throws IOException { clear(BOTH); }
	public void clear(int which) throws IOException {
		check(which, true);
		if (!isSetWallpaperAllowed()) return;
		// The desktop portal has no reset operation. Restore the framework default where supplied.
		Drawable builtIn = getBuiltInDrawable(which == FLAG_LOCK ? FLAG_LOCK : FLAG_SYSTEM);
		if (!(builtIn instanceof BitmapDrawable)) throw new IOException("default_wallpaper");
		offer(((BitmapDrawable)builtIn).getBitmap(), 0, which, true);
	}

	public void setStream(InputStream data) throws IOException { setStream(data, null, true); }
	public int setStream(InputStream data, Rect crop, boolean allowBackup) throws IOException {
		return setStream(data, crop, allowBackup, BOTH);
	}
	public int setStream(InputStream data, Rect crop, boolean allowBackup, int which) throws IOException {
		check(which, true);
		Bitmap b = BitmapFactory.decodeStream(Objects.requireNonNull(data));
		if (b == null) throw new IOException("bitmap");
		try { return setBitmap(b, crop, allowBackup, which); }
		finally { b.recycle(); }
	}

	public ParcelFileDescriptor getWallpaperFile(int which) {
		Image image = image(which);
		if (image == null) return null;
		File temp = null;
		try {
			temp = File.createTempFile("wallpaper", ".png", context == null ? null : context.getCacheDir());
			try (FileOutputStream out = new FileOutputStream(temp)) { out.write(image.png); }
			return ParcelFileDescriptor.open(temp, ParcelFileDescriptor.MODE_READ_ONLY);
		} catch (IOException unavailable) {
			return null;
		} finally {
			if (temp != null) temp.delete();
		}
	}

	public int getWallpaperId(int which) {
		Image image = image(which);
		return image == null ? -1 : image.id;
	}
	public Intent getCropAndSetWallpaperIntent(Uri imageUri) {
		if (!"content".equals(Objects.requireNonNull(imageUri).getScheme())) throw new IllegalArgumentException("imageUri");
		Intent intent = new Intent(ACTION_CROP_AND_SET_WALLPAPER, imageUri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
		if (context != null && intent.resolveActivity(context.getPackageManager()) == null)
			throw new IllegalArgumentException("imageUri");
		return intent;
	}
	public boolean hasResourceWallpaper(int resid) {
		Image current = home, locked = lock;
		return resid != 0 && ((current != null && current.resource == resid) || (locked != null && locked.resource == resid));
	}
	public void forgetLoadedWallpaper() {
		Image current = home, locked = lock;
		if (current != null) current.forget();
		if (locked != null && locked != current) locked.forget();
	}
	public void clearWallpaper() {
		try { clear(); }
		catch (IOException unavailable) { android.util.Log.w("WallpaperManager", "clear", unavailable); }
	}
	public void setResource(int resid) throws IOException { setResource(resid, BOTH); }
	public int setResource(int resid, int which) throws IOException {
		check(which, true);
		Bitmap b = BitmapFactory.decodeResource(resources(), resid);
		if (b == null) throw new IOException("bitmap");
		try { return offer(b, resid, which, false); }
		finally { b.recycle(); }
	}
	public void suggestDesiredDimensions(int minimumWidth, int minimumHeight) {
		if (minimumWidth <= 0 || minimumHeight <= 0) throw new IllegalArgumentException("dimensions");
		width = Math.max(minimumWidth, resources().getDisplayMetrics().widthPixels);
		height = Math.max(minimumHeight, resources().getDisplayMetrics().heightPixels);
		for (Engine engine : engines.values().toArray(new Engine[0]))
			engine.resize(width, height);
	}
	private final Map<IBinder, Engine> engines = new IdentityHashMap<>();
	private float xStep = -1;
	private float yStep = -1;
	private Rect displayPadding;

	/** @hide */
	public void attachEngine(IBinder token, Engine engine) {
		if (engines.containsKey(token))
			throw new IllegalArgumentException();
		engines.put(token, engine);
		if (displayPadding != null)
			engine.onApplyWindowInsets(new WindowInsets(new Rect(displayPadding)));
	}

	/** @hide */
	public void detachEngine(IBinder token, Engine engine) {
		if (engines.get(token) == engine)
			engines.remove(token);
	}

	/** @hide */
	public void reportEngineColors(IBinder token, WallpaperColors colors) {
		Engine engine = engines.get(token);
		if (engine == null)
			return;
		int flags = engine.getWallpaperFlags();
		Map<OnColorsChangedListener, Handler> snapshot;
		synchronized (this) {
			snapshot = new IdentityHashMap<>(listeners);
		}
		for (Map.Entry<OnColorsChangedListener, Handler> entry : snapshot.entrySet()) {
			entry.getValue().post(() -> {
				synchronized (WallpaperManager.this) {
					if (listeners.get(entry.getKey()) != entry.getValue())
						return;
				}
				if (engines.get(token) == engine)
					entry.getKey().onColorsChanged(colors, flags);
			});
		}
	}

	public void setDisplayPadding(Rect padding) {
		if (padding.left < 0 || padding.right < 0 || padding.top < 0 || padding.bottom < 0)
			throw new IllegalArgumentException();
		displayPadding = new Rect(padding);
		for (Engine engine : engines.values().toArray(new Engine[0]))
			engine.onApplyWindowInsets(new WindowInsets(new Rect(padding)));
	}

	public void setWallpaperOffsets(IBinder token, float x, float y) {
		Engine engine = engines.get(token);
		if (engine != null)
			engine.dispatchOffsets(x, y, xStep, yStep);
	}

	public void setWallpaperOffsetSteps(float xStep, float yStep) {
		this.xStep = xStep;
		this.yStep = yStep;
	}

	public void clearWallpaperOffsets(IBinder token) {
		Engine engine = engines.get(token);
		if (engine != null)
			engine.dispatchOffsets(0, 0, -1, -1);
	}

	public void sendWallpaperCommand(IBinder token, String action, int x, int y, int z, Bundle extras) {
		Engine engine = engines.get(token);
		if (engine != null)
			engine.onCommand(action, x, y, z, extras == null ? null : new Bundle(extras), false);
	}
}
