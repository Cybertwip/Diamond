package android.view;

import android.atl.GskCanvas;
import android.atl.annotation.Export;
import android.graphics.Matrix;
import android.graphics.Outline;
import android.graphics.Paint;
import android.graphics.Rect;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

public class RenderNode {

	private long render_node = 0;
	private long transformed_node = 0;
	private List<RenderNode> children = new ArrayList<RenderNode>();
	private List<Long> children_nodes = new ArrayList<Long>();
	private int childCapacity;

	private float width = 0.0f;
	private float height = 0.0f;
	private float scaleX = 1.0f;
	private float scaleY = 1.0f;
	private float translationX = 0.0f;
	private float translationY = 0.0f;
	private float elevation = 0.0f;
	private float rotation = 0.0f;
	private float rotationX = 0.0f;
	private float rotationY = 0.0f;
	private float cameraDistance = 0.0f;
	private float pivotX = 0.0f;
	private float pivotY = 0.0f;
	private boolean clipToBounds = true;
	private boolean clipToOutline = false;
	private float alpha = 1.0f;
	private Outline outline = null;
	/* AOSP: the StretchEffect an EdgeEffect gave this node while it was recorded (RenderNode.stretch()) */
	private float stretchX = 0.0f;
	private float stretchY = 0.0f;

	private native long nativeCreateSnapshot();
	private native long nativeCreateNode(long snapshot);
	private native long nativePatchNode(long node, long old_child, long new_child);
	private native long nativeTransform(long node, float scaleX, float scaleY, float translationX, float translationY, float rotation, float pivotX, float pivotY);
	private native long nativeClip(long node, float left, float top, float right, float bottom);
	private native long nativeStretch(long node, float width, float height, float stretchX, float stretchY);
	protected native void nativeUnref(long node);
	private native long nativeAddStubNode(long snapshot);
	private native long nativeCreateEmpyNode();
	/* the clip, transforms and alpha of android.graphics.RenderNode; returns a new node */
	protected native long nativeApplyProperties(long node, float width, float height, boolean clipToBounds,
	                                            boolean clipToRect, float clipLeft, float clipTop, float clipRight, float clipBottom,
	                                            float clipRadius, long shadowNode,
	                                            float scaleX, float scaleY, float translationX, float translationY,
	                                            float rotation, float pivotX, float pivotY, float alpha);
	/* the elevation shadow of an outline rectangle, a new node; transparent: the caster is translucent
	 * (hwui's kTransparentOccluder), otherwise the shadow is left out behind the outline */
	protected static native long nativeCreateShadowNode(float left, float top, float right, float bottom, float radius, float z,
	                                                    int ambientColor, int spotColor, float lightZ, float lightRadius, boolean transparent);
	/* a blur of sigma and an offset (RenderEffect); returns a new node */
	protected static native long nativeApplyEffect(long node, float sigma, float offsetX, float offsetY);

	public static RenderNode create(String name, View view) {
		return new RenderNode();
	}

	public float getScaleX() {
		return scaleX;
	}

	public boolean setScaleX(float scaleX) {
		boolean changed = this.scaleX != scaleX;
		if (changed && transformed_node != 0) {
			nativeUnref(transformed_node);
			transformed_node = 0;
		}
		this.scaleX = scaleX;
		return changed;
	}

	public float getScaleY() {
		return scaleY;
	}

	public boolean setScaleY(float scaleY) {
		boolean changed = this.scaleY != scaleY;
		if (changed && transformed_node != 0) {
			nativeUnref(transformed_node);
			transformed_node = 0;
		}
		this.scaleY = scaleY;
		return changed;
	}

	public float getTranslationX() {
		return translationX;
	}

	public boolean setTranslationX(float translationX) {
		boolean changed = this.translationX != translationX;
		if (changed && transformed_node != 0) {
			nativeUnref(transformed_node);
			transformed_node = 0;
		}
		this.translationX = translationX;
		return changed;
	}

	public float getTranslationY() {
		return translationY;
	}

	public boolean setTranslationY(float translationY) {
		boolean changed = this.translationY != translationY;
		if (changed && transformed_node != 0) {
			nativeUnref(transformed_node);
			transformed_node = 0;
		}
		this.translationY = translationY;
		return changed;
	}

	public float getElevation() {
		return elevation;
	}

	public boolean setElevation(float elevation) {
		boolean changed = this.elevation != elevation;
		this.elevation = elevation;
		return changed;
	}

	public float getRotation() {
		return rotation;
	}

	public boolean setRotation(float rotation) {
		boolean changed = this.rotation != rotation;
		if (changed && transformed_node != 0) {
			nativeUnref(transformed_node);
			transformed_node = 0;
		}
		this.rotation = rotation;
		return changed;
	}

	public float getRotationX() {
		return rotationX;
	}

	public boolean setRotationX(float rotationX) {
		boolean changed = this.rotationX != rotationX;
		this.rotationX = rotationX;
		return changed;
	}

	public float getRotationY() {
		return rotationY;
	}

	public boolean setRotationY(float rotationY) {
		boolean changed = this.rotationY != rotationY;
		this.rotationY = rotationY;
		return changed;
	}

	public float getCameraDistance() {
		return cameraDistance;
	}

	public boolean setCameraDistance(float cameraDistance) {
		boolean changed = this.cameraDistance != cameraDistance;
		this.cameraDistance = cameraDistance;
		return changed;
	}

	public float getPivotX() {
		return pivotX;
	}

	public boolean setPivotX(float pivotX) {
		boolean changed = this.pivotX != pivotX;
		if (changed && transformed_node != 0) {
			nativeUnref(transformed_node);
			transformed_node = 0;
		}
		this.pivotX = pivotX;
		return changed;
	}

	public float getPivotY() {
		return pivotY;
	}

	public boolean setPivotY(float pivotY) {
		boolean changed = this.pivotY != pivotY;
		if (changed && transformed_node != 0) {
			nativeUnref(transformed_node);
			transformed_node = 0;
		}
		this.pivotY = pivotY;
		return changed;
	}

	public boolean getClipToOutline() {
		return clipToOutline;
	}

	public boolean setClipToOutline(boolean clipToOutline) {
		boolean changed = this.clipToOutline != clipToOutline;
		if (changed && transformed_node != 0) {
			nativeUnref(transformed_node);
			transformed_node = 0;
		}
		this.clipToOutline = clipToOutline;
		return changed;
	}

	public boolean setClipToBounds(boolean clipToBounds) {
		boolean changed = this.clipToBounds != clipToBounds;
		this.clipToBounds = clipToBounds;
		return changed;
	}

	public float getAlpha() {
		return alpha;
	}

	public boolean setAlpha(float alpha) {
		boolean changed = this.alpha != alpha;
		this.alpha = alpha;
		return changed;
	}

	public boolean isValid() {
		return render_node != 0;
	}

	public boolean setLeftTopRightBottom(int left, int top, int right, int bottom) {
		float old_width = width;
		float old_height = height;
		width = right - left;
		height = bottom - top;
		return old_width != width || old_height != height || setTranslationX(left) || setTranslationY(top);
	}

	public boolean offsetLeftAndRight(int offset) {
		return setTranslationX(translationX + offset);
	}

	public boolean offsetTopAndBottom(int offset) {
		return setTranslationY(translationY + offset);
	}

	public void discardDisplayList() {
		nativeUnref(render_node);
		nativeUnref(transformed_node);
		render_node = 0;
		transformed_node = 0;
		children.clear();
		children_nodes.clear();
	}

	/* A hardware renderer owns the whole recorded tree, while discarding
	 * an individual display list must leave its children alone. Detach each
	 * node before processing its children so shared subtrees are safe. */
	protected final void discardDisplayListTree() {
		java.util.ArrayDeque<RenderNode> pending = new java.util.ArrayDeque<>();
		pending.add(this);
		while (!pending.isEmpty()) {
			RenderNode node = pending.removeLast();
			pending.addAll(node.children);
			node.discardDisplayList();
		}
	}

	/* Approximate the local GSK handles, boxed child-node IDs and two
	 * backing arrays on 32-bit ART. ArrayList keeps its capacity on clear.
	 * Child display lists and shared textures are accounted separately. */
	protected final long displayListBytes(boolean allocated) {
		long slots = allocated ? childCapacity : children.size();
		return 8L * slots + 16L * children_nodes.size()
		    + (render_node == 0 ? 0 : 32) + (transformed_node == 0 ? 0 : 32);
	}

	public void destroyDisplayListData() {
		discardDisplayList();
	}

	/* AOSP RenderNode.setLayerType()/setLayerPaint() (hwui LayerProperties setType()/setFromPaint()): the node's
	 * layer; kept and reported as changed like there, but ATL does not render the node into a layer (as
	 * android.graphics.RenderNode.setUseCompositingLayer()) */
	private int layerType;
	private Paint layerPaint;

	public boolean setLayerType(int layerType) {
		boolean changed = this.layerType != layerType;
		this.layerType = layerType;
		return changed;
	}

	/* AOSP RenderNode: whether the node's content overlaps (then a layer is needed for a translucent alpha). The
	 * flag is kept; the node is not rendered by HWUI here. setHasOverlappingRendering() returns whether the
	 * node accepted the property, as AOSP's does. */
	private boolean mHasOverlappingRendering;

	public boolean hasOverlappingRendering() {
		return mHasOverlappingRendering;
	}

	public boolean setHasOverlappingRendering(boolean hasOverlappingRendering) {
		mHasOverlappingRendering = hasOverlappingRendering;
		return true;
	}

	/* AOSP RenderNode shadow colors (default black); kept and returned */
	private int mAmbientShadowColor = 0xFF000000;
	private int mSpotShadowColor = 0xFF000000;

	public boolean setAmbientShadowColor(int color) {
		mAmbientShadowColor = color;
		return true;
	}

	public int getAmbientShadowColor() {
		return mAmbientShadowColor;
	}

	public boolean setSpotShadowColor(int color) {
		mSpotShadowColor = color;
		return true;
	}

	public int getSpotShadowColor() {
		return mSpotShadowColor;
	}

	public boolean setLayerPaint(Paint paint) {
		boolean changed = layerPaint != paint;
		layerPaint = paint;
		return changed;
	}

	public boolean setOutline(Outline outline) {
		boolean changed = Objects.equals(this.outline, outline);
		if (changed && transformed_node != 0) {
			nativeUnref(transformed_node);
			transformed_node = 0;
		}
		this.outline = outline;
		return changed;
	}

	public long getGskNode() {
		if (render_node == 0)
			render_node = nativeCreateEmpyNode();
		long old_render_node = render_node;
		for (int i = 0; i < children.size(); i++) {
			long new_child_node = children.get(i).getGskNode();
			if (new_child_node != children_nodes.get(i)) {
				render_node = nativePatchNode(render_node, children_nodes.get(i), new_child_node);
				children_nodes.set(i, new_child_node);
			}
		}
		if (transformed_node == 0 || old_render_node != render_node) {
			nativeUnref(transformed_node);
			/* hwui RenderNode::applyViewPropertyTransforms(): the stretch applies inside the property transforms */
			long node = (stretchX != 0 || stretchY != 0) ? nativeStretch(render_node, width, height, stretchX, stretchY) : render_node;
			transformed_node = applyProperties(node);
			if (node != render_node)
				nativeUnref(node);
			if (clipToOutline) {
				Rect bounds = new Rect();
				outline.getRect(bounds);
				transformed_node = nativeClip(transformed_node, bounds.left, bounds.top, bounds.right, bounds.bottom);
			}
		}
		return transformed_node;
	}

	/* the node with the property transforms applied (a new node); android.graphics.RenderNode
	 * also applies its position, clip and alpha */
	protected long applyProperties(long node) {
		return nativeTransform(node, scaleX, scaleY, translationX, translationY, rotation, pivotX, pivotY);
	}

	/* the properties changed, the node has to be transformed again */
	protected void invalidateGskNode() {
		nativeUnref(transformed_node);
		transformed_node = 0;
	}

	protected void prepareRecording(int width, int height) {
		this.width = width;
		this.height = height;
		children.clear();
		children_nodes.clear();
	}

	protected long createRecordingSnapshot() {
		return nativeCreateSnapshot();
	}

	/* a render node drawn into the recording canvas of this one */
	protected void recordChild(long snapshot, RenderNode node) {
		/* gtk_snapshot_append_node() may unpack container nodes since GTK 4.22 https://gitlab.gnome.org/GNOME/gtk/-/merge_requests/9488
		 * We prevent this using stub nodes, because we need the container nodes as handles in nativePatchNode() */
		long stub_node = nativeAddStubNode(snapshot);
		children.add(node);
		children_nodes.add(stub_node);
		if (children.size() > childCapacity)
			childCapacity = Math.max(10, childCapacity + (childCapacity >> 1));
	}

	/* ATL: the render nodes drawn into the canvas of a view (GskCanvas.deferred_children) */
	public void recordDeferredChild(long snapshot, RenderNode node) {
		recordChild(snapshot, node);
	}

	/* ATL: what the view drew, with its render nodes as they are now; returns a new node */
	@Export
	public long resolveDeferredChildren(long node) {
		for (int i = 0; i < children.size(); i++)
			node = nativePatchNode(node, children_nodes.get(i), children.get(i).getGskNode());
		children.clear();
		children_nodes.clear();
		return node;
	}

	public DisplayListCanvas start(int width, int height) {
		prepareRecording(width, height);
		GskCanvas canvas = new GskCanvas(nativeCreateSnapshot()) {
			@Override
			public void drawRenderNode(RenderNode node) {
				recordChild(snapshot, node);
			}
		};
		canvas.width = width;
		canvas.height = height;
		return canvas;
	}

	public void end(DisplayListCanvas canvas) {
		((GskCanvas)canvas).finishRecording(this);
		nativeUnref(render_node);
		render_node = nativeCreateNode(((GskCanvas)canvas).snapshot);
		/* the canvas started without a stretch (AOSP: View clears it before recording) */
		stretchX = ((GskCanvas)canvas).stretch_x;
		stretchY = ((GskCanvas)canvas).stretch_y;
		((GskCanvas)canvas).snapshot = 0;
		if (transformed_node != 0) {
			nativeUnref(transformed_node);
			transformed_node = 0;
		}
	}

	public void getMatrix(Matrix matrix) {
		matrix.reset();
		matrix.setTranslate(translationX, translationY);
		matrix.preRotate(rotation, pivotX, pivotY);
		matrix.preScale(scaleX, scaleY, pivotX, pivotY);
	}

	/* AOSP RenderNode.getInverseMatrix(): getMatrix() inverted, as android.graphics.RenderNode does here */
	public void getInverseMatrix(Matrix outMatrix) {
		Matrix matrix = new Matrix();
		getMatrix(matrix);
		matrix.invert(outMatrix);
	}
}
