package org.diamond.ram64;

import android.app.Activity;
import android.app.ActivityManager;
import android.content.Intent;
import android.os.Build;
import android.os.Bundle;
import android.webkit.*;
import java.io.*;
public final class MainActivity extends Activity {
    private WebView web;
    private boolean visible;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != 0)
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 1);
        web = new WebView(this);
        setContentView(web);
        web.setOnApplyWindowInsetsListener((view,insets) -> {
            view.setPadding(insets.getSystemWindowInsetLeft(),insets.getSystemWindowInsetTop(),
                            insets.getSystemWindowInsetRight(),insets.getSystemWindowInsetBottom());
            return insets;
        });
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        web.addJavascriptInterface(new Bridge(), "RAM64Android");
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) { return true; }
        });
        try (InputStream source=getAssets().open("index.html"); ByteArrayOutputStream out=new ByteArrayOutputStream()) {
            byte[] buf=new byte[8192];
            for (int n; (n=source.read(buf))>0;) out.write(buf,0,n);
            web.loadDataWithBaseURL("http://127.0.0.1/",out.toString("UTF-8"),"text/html","UTF-8",null);
        } catch (IOException err) { throw new IllegalStateException(err); }
    }
    public final class Bridge {
        @JavascriptInterface public int cpus() { return Runtime.getRuntime().availableProcessors(); }
        @JavascriptInterface public int memoryMiB() {
            ActivityManager.MemoryInfo info = new ActivityManager.MemoryInfo();
            getSystemService(ActivityManager.class).getMemoryInfo(info);
            return (int)(info.totalMem >> 20);
        }
        @JavascriptInterface public String snapshot() { return NativeWorker.snapshot(); }
        @JavascriptInterface public void configure(int cpus, int mib) {
            runOnUiThread(() -> {
                if (isDestroyed() || !visible) return;
                Intent intent = new Intent(MainActivity.this,WorkerService.class);
                if (cpus == 0) { stopService(intent); return; }
                if (cpus < 1 || cpus > Math.min(cpus(),32) || mib < 4*cpus || mib > 1024) return;
                try {
                    startForegroundService(intent.putExtra("cpus",cpus).putExtra("mib",mib));
                } catch (IllegalStateException | SecurityException denied) {
                    web.evaluateJavascript("window.ram64ServiceError()",null);
                }
            });
        }
    }
    @Override protected void onStart() { super.onStart(); visible=true; }
    @Override protected void onStop() { visible=false; super.onStop(); }
    @Override protected void onDestroy() { web.destroy(); super.onDestroy(); }
}
