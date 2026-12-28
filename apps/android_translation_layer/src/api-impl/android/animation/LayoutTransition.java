/*
 * Copyright (C) 2010 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package android.animation;

import android.view.View;
import android.view.ViewGroup;
import android.view.ViewTreeObserver;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;
import android.view.animation.AccelerateDecelerateInterpolator;
import android.view.animation.DecelerateInterpolator;
import java.util.ArrayList;
import java.util.List;

/* Adapted from AOSP LayoutTransition. Use ATL's per-window pre-draw observer in
 * place of ViewRootImpl to batch sibling and ancestor animations after layout. */
public class LayoutTransition {

	public static final int CHANGE_APPEARING = 0;
	public static final int CHANGE_DISAPPEARING = 1;
	public static final int APPEARING = 2;
	public static final int DISAPPEARING = 3;
	public static final int CHANGING = 4;

	private static final int FLAG_APPEARING = 0x01;
	private static final int FLAG_DISAPPEARING = 0x02;
	private static final int FLAG_CHANGE_APPEARING = 0x04;
	private static final int FLAG_CHANGE_DISAPPEARING = 0x08;
	private static final int FLAG_CHANGING = 0x10;

	private static final long DEFAULT_DURATION = 300;

	/* AOSP: by default appearing/disappearing and the change animations related to them are enabled (not CHANGING) */
	private int mTransitionTypes = FLAG_CHANGE_APPEARING | FLAG_CHANGE_DISAPPEARING | FLAG_APPEARING | FLAG_DISAPPEARING;

	private static final TimeInterpolator FADE = new AccelerateDecelerateInterpolator();
	private static final TimeInterpolator MOVE = new DecelerateInterpolator();
	private final TimeInterpolator[] mInterpolators = {MOVE, MOVE, FADE, FADE, MOVE};
	private final Animator[] mDefaultChanges = new Animator[5];
	private final Animator[] mAnimators = new Animator[5];
	private final long[] mDurations = {DEFAULT_DURATION, DEFAULT_DURATION, DEFAULT_DURATION, DEFAULT_DURATION, DEFAULT_DURATION};
	/* AOSP: mChangingAppearingDelay 0, mChangingDisappearingDelay DEFAULT_DURATION, mAppearingDelay DEFAULT_DURATION,
	 * mDisappearingDelay 0, mChangingDelay 0 */
	private final long[] mStartDelays = {0, DEFAULT_DURATION, DEFAULT_DURATION, 0, 0};

	public LayoutTransition() {
		ObjectAnimator change = ObjectAnimator.ofPropertyValuesHolder((Object)null,
		    PropertyValuesHolder.ofInt("left", 0, 1), PropertyValuesHolder.ofInt("top", 0, 1),
		    PropertyValuesHolder.ofInt("right", 0, 1), PropertyValuesHolder.ofInt("bottom", 0, 1),
		    PropertyValuesHolder.ofInt("scrollX", 0, 1), PropertyValuesHolder.ofInt("scrollY", 0, 1));
		mAnimators[CHANGE_APPEARING] = mDefaultChanges[CHANGE_APPEARING] = change;
		mAnimators[CHANGE_DISAPPEARING] = mDefaultChanges[CHANGE_DISAPPEARING] = change.clone();
		mAnimators[CHANGING] = mDefaultChanges[CHANGING] = change.clone();
		mAnimators[APPEARING] = ObjectAnimator.ofFloat(null, "alpha", 0f, 1f);
		mAnimators[DISAPPEARING] = ObjectAnimator.ofFloat(null, "alpha", 1f, 0f);
		for (int type = 0; type < mAnimators.length; type++) {
			mAnimators[type].setDuration(DEFAULT_DURATION);
			mAnimators[type].setStartDelay(mStartDelays[type]);
			mAnimators[type].setInterpolator(mInterpolators[type]);
		}
	}

	private static int flag(int transitionType) {
		switch (transitionType) {
			case APPEARING:
				return FLAG_APPEARING;
			case DISAPPEARING:
				return FLAG_DISAPPEARING;
			case CHANGE_APPEARING:
				return FLAG_CHANGE_APPEARING;
			case CHANGE_DISAPPEARING:
				return FLAG_CHANGE_DISAPPEARING;
			case CHANGING:
				return FLAG_CHANGING;
		}
		return 0;
	}

	private static boolean valid(int transitionType) {
		return transitionType >= CHANGE_APPEARING && transitionType <= CHANGING;
	}

	public void enableTransitionType(int transitionType) {
		mTransitionTypes |= flag(transitionType);
	}

	public void disableTransitionType(int transitionType) {
		mTransitionTypes &= ~flag(transitionType);
	}

	public boolean isTransitionTypeEnabled(int transitionType) {
		int flag = flag(transitionType);
		return flag != 0 && (mTransitionTypes & flag) == flag;
	}

	public void setStartDelay(int transitionType, long delay) {
		if (valid(transitionType))
			mStartDelays[transitionType] = delay;
	}

	/* AOSP getStartDelay(): 0 for an unknown type */
	public long getStartDelay(int transitionType) {
		return valid(transitionType) ? mStartDelays[transitionType] : 0;
	}

	public void setAnimator(int transitionType, Animator animator) {
		if (valid(transitionType))
			mAnimators[transitionType] = animator;
	}

	/* AOSP getAnimator(): null for an unknown type */
	public Animator getAnimator(int transitionType) {
		return valid(transitionType) ? mAnimators[transitionType] : null;
	}

	/* AOSP setDuration(long): all five durations */
	public void setDuration(long duration) {
		for (int i = 0; i < mDurations.length; i++)
			mDurations[i] = duration;
	}

	public void setDuration(int transitionType, long duration) {
		if (valid(transitionType))
			mDurations[transitionType] = duration;
	}

	/* AOSP getDuration(): 0 for an unknown type */
	public long getDuration(int transitionType) {
		return valid(transitionType) ? mDurations[transitionType] : 0;
	}

	public void setInterpolator(int transitionType, TimeInterpolator interpolator) {
		if (valid(transitionType)) mInterpolators[transitionType] = interpolator;
	}

	public TimeInterpolator getInterpolator(int transitionType) {
		return valid(transitionType) ? mInterpolators[transitionType] : null;
	}

	public interface TransitionListener {
		public void startTransition(LayoutTransition transition, ViewGroup container, View view, int transitionType);

		public void endTransition(LayoutTransition transition, ViewGroup container, View view, int transitionType);
	}

	private ArrayList<TransitionListener> mListeners;
	private boolean mAnimateParentHierarchy = true;

	public void addTransitionListener(TransitionListener listener) {
		if (mListeners == null) {
			mListeners = new ArrayList<TransitionListener>();
		}
		mListeners.add(listener);
	}

	public void removeTransitionListener(TransitionListener listener) {
		if (mListeners == null) {
			return;
		}
		mListeners.remove(listener);
	}

	public List<TransitionListener> getTransitionListeners() {
		return mListeners;
	}

	public void setAnimateParentHierarchy(boolean animateParentHierarchy) {
		mAnimateParentHierarchy = animateParentHierarchy;
	}

	private final Map<View, Animator> appearing = new LinkedHashMap<>();
	private final Map<View, Animator> disappearing = new LinkedHashMap<>();
	private final Map<View, Animator> changing = new LinkedHashMap<>();
	private final Map<View, View.OnLayoutChangeListener> pending = new LinkedHashMap<>();
	private ViewGroup captureParent;
	private long staggerDelay;
	private final ViewTreeObserver.OnPreDrawListener preDraw = () -> {
		finishCapture();
		startChangingAnimations();
		return true;
	};

	public boolean isChangingLayout() {
		return !changing.isEmpty();
	}

	public boolean isRunning() {
		return isChangingLayout() || !appearing.isEmpty() || !disappearing.isEmpty();
	}

	/* AOSP: the stagger of the change animations (CHANGE_APPEARING, CHANGE_DISAPPEARING, CHANGING), default 0 */
	private long mChangingAppearingStagger = 0;
	private long mChangingDisappearingStagger = 0;
	private long mChangingStagger = 0;

	public void setStagger(int transitionType, long duration) {
		switch (transitionType) {
			case CHANGE_APPEARING:
				mChangingAppearingStagger = duration;
				break;
			case CHANGE_DISAPPEARING:
				mChangingDisappearingStagger = duration;
				break;
			case CHANGING:
				mChangingStagger = duration;
				break;
			// noop other cases
		}
	}

	public long getStagger(int transitionType) {
		switch (transitionType) {
			case CHANGE_APPEARING:
				return mChangingAppearingStagger;
			case CHANGE_DISAPPEARING:
				return mChangingDisappearingStagger;
			case CHANGING:
				return mChangingStagger;
		}
		// shouldn't reach here
		return 0;
	}

	private void notifyListeners(ViewGroup parent, View child, int type, boolean start) {
		if (mListeners == null || mListeners.isEmpty()) return;
		// A listener can remove itself, or replace the whole transition.
		for (TransitionListener listener : new ArrayList<>(mListeners)) {
			if (start) listener.startTransition(this, parent, child, type);
			else listener.endTransition(this, parent, child, type);
		}
	}

	private void configure(Animator animation, int type, long delay) {
		animation.setDuration(mDurations[type]);
		animation.setStartDelay(mStartDelays[type] + delay);
		// Preserve the curve of a custom animator unless explicitly overridden.
		if (mInterpolators[type] != (type == APPEARING || type == DISAPPEARING ? FADE : MOVE))
			animation.setInterpolator(mInterpolators[type]);
	}

	private void animateChild(ViewGroup parent, View child, int type) {
		Animator template = mAnimators[type];
		if (template == null) {
			notifyListeners(parent, child, type, false);
			return;
		}
		Map<View, Animator> active = type == APPEARING ? appearing : disappearing;
		Animator animation = template.clone();
		animation.setTarget(child);
		configure(animation, type, 0);
		float previousAlpha = child.getAlpha();
		animation.addListener(new AnimatorListenerAdapter() {
			@Override public void onAnimationEnd(Animator ended) {
				active.remove(child, ended);
				if (type == DISAPPEARING) child.setAlpha(previousAlpha);
				notifyListeners(parent, child, type, false);
			}
		});
		active.put(child, animation);
		startAtZero(animation);
	}

	private static void startAtZero(Animator animation) {
		// Set the initial frame even during the start delay.
		if (animation instanceof ObjectAnimator) ((ObjectAnimator)animation).setCurrentPlayTime(0);
		animation.start();
	}

	private void capture(ViewGroup parent, View subject, int type) {
		Animator template = mAnimators[type];
		if (template == null || !parent.getViewTreeObserver().isAlive()) return;
		if (captureParent != null && captureParent != parent) finishCapture();
		staggerDelay = 0;
		for (int i = 0; i < parent.getChildCount(); ++i) {
			View sibling = parent.getChildAt(i);
			if (sibling != subject) watch(parent, sibling, template, type);
		}
		if (mAnimateParentHierarchy) {
			ViewGroup group = parent;
			while (group.getParent() instanceof ViewGroup) {
				ViewGroup ancestor = (ViewGroup)group.getParent();
				watch(ancestor, group, mDefaultChanges[type], type);
				group = ancestor;
			}
		}
		if (captureParent == null && !pending.isEmpty()) {
			captureParent = parent;
			parent.getViewTreeObserver().addOnPreDrawListener(preDraw);
		}
	}

	private static boolean valuesChanged(Animator animation) {
		if (!(animation instanceof ValueAnimator)) return true;
		PropertyValuesHolder[] values = ((ValueAnimator)animation).getValues();
		if (values == null) return true;
		for (PropertyValuesHolder value : values) {
			Keyframes frames = value.mKeyframes;
			if (frames instanceof KeyframeSet) {
				KeyframeSet set = (KeyframeSet)frames;
				if (set.mFirstKeyframe == null || set.mLastKeyframe == null ||
				    !Objects.equals(set.mFirstKeyframe.getValue(), set.mLastKeyframe.getValue())) return true;
			} else if (!Objects.equals(frames.getValue(0), frames.getValue(1))) return true;
		}
		return false;
	}

	private void watch(ViewGroup parent, View child, Animator template, int type) {
		if (pending.containsKey(child) || (child.getWidth() == 0 && child.getHeight() == 0)) return;
		Animator animation = template.clone();
		animation.setTarget(child);
		animation.setupStartValues();
		View.OnLayoutChangeListener listener = new View.OnLayoutChangeListener() {
			@Override public void onLayoutChange(View view, int l, int t, int r, int b,
			                                     int oldL, int oldT, int oldR, int oldB) {
				if (pending.get(child) != this) return;
				animation.setupEndValues();
				if (!valuesChanged(animation)) return;
				child.removeOnLayoutChangeListener(this);
				pending.remove(child);
				configure(animation, type, staggerDelay);
				staggerDelay += getStagger(type);
				Animator old = changing.get(child);
				if (old != null) old.cancel();
				changing.put(child, animation);
				animation.addListener(new AnimatorListenerAdapter() {
					@Override public void onAnimationStart(Animator started) {
						notifyListeners(parent, child, type, true);
					}
					@Override public void onAnimationEnd(Animator ended) {
						changing.remove(child, ended);
						notifyListeners(parent, child, type, false);
					}
				});
			}
		};
		pending.put(child, listener);
		child.addOnLayoutChangeListener(listener);
	}

	// One observer per batch, even for a long list. Unchanged children need no
	// expiry animators. They lose their layout listeners on pre-draw or detach.
	private void finishCapture() {
		if (captureParent == null) return;
		ViewTreeObserver observer = captureParent.getViewTreeObserver();
		if (observer.isAlive()) observer.removeOnPreDrawListener(preDraw);
		captureParent = null;
		for (Map.Entry<View, View.OnLayoutChangeListener> entry : pending.entrySet())
			entry.getKey().removeOnLayoutChangeListener(entry.getValue());
		pending.clear();
	}

	/** @hide */
	public void startChangingAnimations() {
		for (Animator animation : new ArrayList<>(changing.values()))
			if (!animation.isStarted()) startAtZero(animation);
	}

	/** @hide */
	public void endChangingAnimations() {
		finishCapture();
		for (Animator animation : new ArrayList<>(changing.values())) {
			if (!animation.isStarted()) animation.start();
			animation.end();
		}
	}

	/** @hide */
	public void cancel() {
		finishCapture();
		cancel(CHANGING);
		cancel(APPEARING);
		cancel(DISAPPEARING);
	}

	/** @hide */
	public void cancel(int type) {
		if (!valid(type)) return;
		Map<View, Animator> active = type == APPEARING ? appearing : type == DISAPPEARING ? disappearing : changing;
		if (active.isEmpty()) return;
		// Callbacks can start another transition. Only retire this snapshot.
		Map<View, Animator> snapshot = new LinkedHashMap<>(active);
		for (Map.Entry<View, Animator> entry : snapshot.entrySet()) {
			Animator animation = entry.getValue();
			if (active.get(entry.getKey()) != animation) continue;
			if (active == changing) animation.cancel();
			else animation.end();
			active.remove(entry.getKey(), animation);
		}
	}

	/** @hide */
	public void layoutChange(ViewGroup parent) {
		if (isTransitionTypeEnabled(CHANGING) && !isRunning() && parent.getWindowVisibility() == View.VISIBLE)
			capture(parent, null, CHANGING);
	}

	private void changeChild(ViewGroup parent, View child, int type, boolean relayout) {
		if (parent.getWindowVisibility() != View.VISIBLE) return;
		int change = type == APPEARING ? CHANGE_APPEARING : CHANGE_DISAPPEARING;
		boolean animate = isTransitionTypeEnabled(type);
		boolean move = relayout && isTransitionTypeEnabled(change);
		if (animate) {
			cancel(type == APPEARING ? DISAPPEARING : APPEARING);
			Animator previous = (type == APPEARING ? appearing : disappearing).get(child);
			if (previous != null) previous.end();
		}
		if (move) cancel(change);
		View.OnLayoutChangeListener oldCapture = pending.remove(child);
		if (oldCapture != null) child.removeOnLayoutChangeListener(oldCapture);
		if (animate) notifyListeners(parent, child, type, true);
		if (move) capture(parent, child, change);
		if (animate) animateChild(parent, child, type);
	}

	public void addChild(ViewGroup parent, View child) {
		changeChild(parent, child, APPEARING, true);
	}

	@Deprecated
	public void showChild(ViewGroup parent, View child) {
		addChild(parent, child);
	}

	public void showChild(ViewGroup parent, View child, int oldVisibility) {
		changeChild(parent, child, APPEARING, oldVisibility == View.GONE);
	}

	public void removeChild(ViewGroup parent, View child) {
		changeChild(parent, child, DISAPPEARING, true);
	}

	@Deprecated
	public void hideChild(ViewGroup parent, View child) {
		removeChild(parent, child);
	}

	public void hideChild(ViewGroup parent, View child, int newVisibility) {
		changeChild(parent, child, DISAPPEARING, newVisibility == View.GONE);
	}
}
