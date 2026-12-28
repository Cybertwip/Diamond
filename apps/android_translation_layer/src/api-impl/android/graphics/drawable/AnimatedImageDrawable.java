package android.graphics.drawable;

import android.graphics.Canvas;
import android.graphics.ColorFilter;
import android.graphics.PixelFormat;
import java.util.ArrayList;

/* Movie composes GIF frames and implements their disposal rules. Keep the
 * framework's empty-constructor behavior until a decoder provides frames. */
public class AnimatedImageDrawable extends Drawable implements Animatable2 {

	public static final int REPEAT_INFINITE = -1;
	@Deprecated
	public static final int LOOP_INFINITE = REPEAT_INFINITE;
	private static final int REPEAT_UNDEFINED = -2;

	private int mRepeatCount = REPEAT_UNDEFINED;
	private int mAlpha = 255;
	private ColorFilter mColorFilter;
	private ArrayList<Animatable2.AnimationCallback> mAnimationCallbacks = null;

	private android.graphics.Movie movie;
	private android.graphics.Bitmap overlay;
	private int width, height, frame, repeats;
	private android.graphics.Rect crop;
	private boolean running;
	private final android.graphics.Paint paint = new android.graphics.Paint(android.graphics.Paint.FILTER_BITMAP_FLAG);
	private final Runnable advance = this::advanceFrame;

	public AnimatedImageDrawable() {}

	/** @hide */
	public AnimatedImageDrawable(android.graphics.Movie source, int width, int height, android.graphics.Rect crop,
			android.graphics.PostProcessor postProcessor) {
		movie = source;
		mRepeatCount = source.getRepeatCount();
		this.width = width;
		this.height = height;
		this.crop = crop == null ? new android.graphics.Rect(0, 0, width, height) : new android.graphics.Rect(crop);
		if (postProcessor != null) {
			// Record once in the decoded coordinate space and replay over each frame.
			overlay = android.graphics.Bitmap.createBitmap(this.crop.width(), this.crop.height(), android.graphics.Bitmap.Config.ARGB_8888);
			int format = postProcessor.onPostProcess(new Canvas(overlay));
			if (format != PixelFormat.UNKNOWN && format != PixelFormat.TRANSLUCENT && format != PixelFormat.OPAQUE)
				throw new IllegalArgumentException("invalid return from postProcess: " + format);
		}
	}

	private void requireMovie() {
		if (movie == null) throw new IllegalStateException("Empty AnimatedImageDrawable");
	}

	private void scheduleNext() {
		int delay = movie.getFrameDelay(frame);
		scheduleSelf(advance, android.os.SystemClock.uptimeMillis() + (delay < 20 ? 100 : delay));
	}

	private void advanceFrame() {
		if (!running) return;
		if (frame + 1 == movie.getFrameCount()) {
			if (mRepeatCount != REPEAT_INFINITE && repeats >= mRepeatCount) {
				stop();
				return;
			}
			repeats++;
			frame = 0;
		} else frame++;
		movie.setFrameIndex(frame);
		invalidateSelf();
		scheduleNext();
	}

	private void dispatch(boolean start) {
		if (mAnimationCallbacks == null) return;
		for (Animatable2.AnimationCallback cb : new ArrayList<>(mAnimationCallbacks)) {
			if (start) cb.onAnimationStart(this);
			else cb.onAnimationEnd(this);
		}
	}

	public void setRepeatCount(int repeatCount) {
		if (repeatCount < REPEAT_INFINITE) {
			throw new IllegalArgumentException("invalid value passed to setRepeatCount" + repeatCount);
		}
		mRepeatCount = repeatCount;
	}

	@Deprecated
	public void setLoopCount(int loopCount) {
		setRepeatCount(loopCount);
	}

	public int getRepeatCount() {
		requireMovie();
		return mRepeatCount;
	}

	@Deprecated
	public int getLoopCount(int loopCount) {
		return getRepeatCount();
	}

	@Override
	public int getIntrinsicWidth() {
		return crop == null ? 0 : crop.width();
	}

	@Override
	public int getIntrinsicHeight() {
		return crop == null ? 0 : crop.height();
	}

	@Override
	public void draw(Canvas canvas) {
		requireMovie();
		android.graphics.Rect bounds = getBounds();
		if (bounds.isEmpty()) return;
		int save = canvas.save();
		try {
			canvas.clipRect(bounds);
			canvas.translate(bounds.left, bounds.top);
			canvas.scale((float)bounds.width() / crop.width(), (float)bounds.height() / crop.height());
			int frameSpace = canvas.save();
			canvas.translate(-crop.left, -crop.top);
			canvas.scale((float)width / movie.width(), (float)height / movie.height());
			movie.draw(canvas, 0, 0, paint);
			canvas.restoreToCount(frameSpace);
			if (overlay != null) canvas.drawBitmap(overlay, 0, 0, paint);
		} finally {
			canvas.restoreToCount(save);
		}
	}

	@Override
	public void setAlpha(int alpha) {
		if (alpha < 0 || alpha > 255) {
			throw new IllegalArgumentException("Alpha must be between 0 and 255! provided " + alpha);
		}
		mAlpha = alpha;
		paint.setAlpha(alpha);
		invalidateSelf();
	}

	@Override
	public int getAlpha() {
		return mAlpha;
	}

	@Override
	public void setColorFilter(ColorFilter colorFilter) {
		mColorFilter = colorFilter;
		paint.setColorFilter(colorFilter);
		invalidateSelf();
	}

	@Override
	public ColorFilter getColorFilter() {
		return mColorFilter;
	}

	@Override
	public int getOpacity() {
		return PixelFormat.TRANSLUCENT;
	}

	@Override
	public boolean isRunning() {
		requireMovie();
		return running;
	}

	@Override
	public void start() {
		requireMovie();
		if (running) return;
		frame = repeats = 0;
		movie.setFrameIndex(frame);
		running = true;
		dispatch(true);
		invalidateSelf();
		if (running) scheduleNext();
	}

	@Override
	public void stop() {
		requireMovie();
		if (!running) return;
		running = false;
		unscheduleSelf(advance);
		dispatch(false);
	}

	@Override
	public void registerAnimationCallback(Animatable2.AnimationCallback callback) {
		if (callback == null) {
			return;
		}
		if (mAnimationCallbacks == null) {
			mAnimationCallbacks = new ArrayList<Animatable2.AnimationCallback>();
		}
		if (!mAnimationCallbacks.contains(callback)) {
			mAnimationCallbacks.add(callback);
		}
	}

	@Override
	public boolean unregisterAnimationCallback(Animatable2.AnimationCallback callback) {
		if (callback == null || mAnimationCallbacks == null || !mAnimationCallbacks.remove(callback)) {
			return false;
		}
		if (mAnimationCallbacks.isEmpty()) {
			clearAnimationCallbacks();
		}
		return true;
	}

	@Override
	public void clearAnimationCallbacks() {
		mAnimationCallbacks = null;
	}
}
