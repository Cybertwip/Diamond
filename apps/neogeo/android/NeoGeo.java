package com.cybertwip.neogeo;

import android.app.Activity;
import android.content.Intent;
import android.graphics.*;
import android.net.Uri;
import android.os.Bundle;
import android.view.*;
import android.widget.Toast;
import java.io.File;

public final class NeoGeo extends Activity {
    static { System.loadLibrary("neogeo"); }
    private static native void start(String path);
    private static native boolean draw(Bitmap bitmap);
    private static native void key(int code);
    private static native void tap(int x, int y);
    private static native String action();
    private static boolean started;
    private StoreView store;
    private class StoreView extends View implements Runnable {
        Bitmap frame;
        final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
        StoreView() { super(NeoGeo.this); }
        protected void onSizeChanged(int w, int h, int oldWidth, int oldHeight) {
            if (w*h == 0) return;
            float scale = Math.min(1f, 1440f / w);
            frame = Bitmap.createBitmap(Math.round(w*scale), Math.round(h*scale), Bitmap.Config.ARGB_8888);
        }
        public void run() {
            if (frame != null && NeoGeo.draw(frame)) invalidate();
            String command = action();
            if (command != null) open(command);
            postDelayed(this, 40);
        }
        protected void onDraw(Canvas canvas) {
            if (frame != null) canvas.drawBitmap(frame,null,new Rect(0,0,getWidth(),getHeight()),paint);
        }
        public boolean onTouchEvent(MotionEvent e) {
            if (e.getActionMasked()==MotionEvent.ACTION_UP && frame!=null)
                tap((int)(e.getX()*frame.getWidth()/getWidth()),(int)(e.getY()*frame.getHeight()/getHeight()));
            return true;
        }
    }
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        if (!started) { start(getCacheDir().getAbsolutePath()); started=true; }
        store=new StoreView(); setContentView(store);
    }
    protected void onResume() { super.onResume(); store.post(store); }
    protected void onPause() { store.removeCallbacks(store); super.onPause(); }
    public void onBackPressed() { key(1); }
    public boolean onKeyDown(int code, KeyEvent event) {
        switch(code) {
            case KeyEvent.KEYCODE_DPAD_LEFT: key(2); return true;
            case KeyEvent.KEYCODE_DPAD_RIGHT: key(3); return true;
            case KeyEvent.KEYCODE_DPAD_UP: key(4); return true;
            case KeyEvent.KEYCODE_DPAD_DOWN: key(5); return true;
            case KeyEvent.KEYCODE_ENTER: case KeyEvent.KEYCODE_DPAD_CENTER: case KeyEvent.KEYCODE_BUTTON_A: key(6); return true;
            case KeyEvent.KEYCODE_BUTTON_B: key(1); return true;
            default: return super.onKeyDown(code,event);
        }
    }
    private void open(String command) {
        try {
            if (command.equals("close")) { finish(); return; }
            if (command.startsWith("https://cybertwip.com/")) {
                startActivity(new Intent(Intent.ACTION_VIEW,Uri.parse(command))); return;
            }
            File f=new File(command);
            if (!getCacheDir().equals(f.getParentFile()) || !f.getName().endsWith(".apk")) return;
            Uri uri=Uri.parse("content://com.cybertwip.neogeo.release/"+f.getName());
            startActivity(new Intent(Intent.ACTION_VIEW).setDataAndType(uri,Downloads.MIME)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
        } catch (RuntimeException ex) {
            Toast.makeText(this,"Unable to open the installer or link",Toast.LENGTH_LONG).show();
        }
    }
}
