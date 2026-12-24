// SPDX-License-Identifier: MPL-2.0
package org.diamond.hyperram;

import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.os.Bundle;
import android.view.*;
import android.widget.*;
import java.util.*;

public final class MainActivity extends Activity {
    private static final int GOLD=0xffffd635, MUTED=0xffcfc9bb, BACK=0xff161511;
    private LinearLayout content;
    private TextView amount, details, status;
    private SeekBar slider;
    private ProgressBar progress;
    private Button test, choose;
    private int physical, max;
    private long installed;
    private Thread worker;

    private int dp(int n) { return Math.round(n*getResources().getDisplayMetrics().density); }
    private TextView text(String title,int size,int color) {
        TextView v=new TextView(this);
        v.setText(title);
        v.setTextSize(size);
        v.setTextColor(color);
        if (size>=20) v.setTypeface(Typeface.DEFAULT_BOLD);
        v.setPadding(0,dp(8),0,dp(8));
        content.addView(v);
        return v;
    }
    private Button button(String title) {
        Button v=new Button(this);
        v.setText(title);
        v.setAllCaps(false);
        v.setTextColor(BACK);
        v.setBackgroundTintList(ColorStateList.valueOf(GOLD));
        content.addView(v);
        return v;
    }
    private void select(int step) {
        physical=HyperPool.budget(step,max);
        amount.setText(HyperPool.size((long)physical*HyperPool.MB)+" physical  ×  16");
        details.setText(HyperPool.size((long)physical*HyperPool.MB*HyperPool.FACTOR)+" Hyper RAM");
        status.setText("Ready to fill and verify the logical pool.");
        progress.setProgress(0);
    }
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        ActivityManager.MemoryInfo memory=new ActivityManager.MemoryInfo();
        getSystemService(ActivityManager.class).getMemoryInfo(memory);
        installed=memory.totalMem;
        max=(int)Math.min(HyperPool.MAX,installed/HyperPool.MB);
        ScrollView scroll=new ScrollView(this);
        scroll.setBackgroundColor(BACK);
        scroll.setOnApplyWindowInsetsListener((v,insets) -> {
            v.setPadding(insets.getSystemWindowInsetLeft(),insets.getSystemWindowInsetTop(),
                insets.getSystemWindowInsetRight(),insets.getSystemWindowInsetBottom());
            return insets;
        });
        content=new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(24),dp(24),dp(24),dp(24));
        scroll.addView(content);
        setContentView(scroll);
        TextView title=text("HyperRAM",30,GOLD);
        android.graphics.drawable.Drawable icon=getApplicationInfo().loadIcon(getPackageManager());
        icon.setBounds(0,0,dp(46),dp(46));
        title.setCompoundDrawables(icon,null,null,null);
        title.setCompoundDrawablePadding(dp(12));
        text(HyperPool.size(installed)+" installed RAM",15,MUTED);
        amount=text("",20,0xffffffff);
        details=text("",28,GOLD);
        slider=new SeekBar(this);
        slider.setMax(1000);
        slider.setThumbTintList(ColorStateList.valueOf(GOLD));
        slider.setProgressTintList(ColorStateList.valueOf(GOLD));
        slider.setContentDescription("Physical RAM budget");
        slider.setPadding(dp(12),dp(10),dp(12),dp(10));
        content.addView(slider);
        text("16 MB to "+HyperPool.size((long)max*HyperPool.MB)+" physical. Capacity depends on compression and the Android heap limit.",14,MUTED);
        progress=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);
        progress.setProgressTintList(ColorStateList.valueOf(GOLD));
        content.addView(progress);
        status=text("",15,0xffffffff);
        test=button("Exhaustion Test");
        test.setOnClickListener(v -> {
            if (worker!=null) worker.interrupt();
            else startTest();
        });
        text("Launch an app",20,0xffffffff);
        text("Compatible apps receive the physical budget and logical limit. Other apps keep their own memory settings.",14,MUTED);
        choose=button("Choose app…");
        choose.setOnClickListener(v -> chooseApp());
        slider.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            public void onProgressChanged(SeekBar bar,int step,boolean user) { select(step); }
            public void onStartTrackingTouch(SeekBar bar) {}
            public void onStopTrackingTouch(SeekBar bar) {}
        });
        slider.setProgress(HyperPool.initial(max));
        select(slider.getProgress());
    }

    private void startTest() {
        int mb=physical;
        // The repeating pattern takes under 3 KB per block with DEFLATE.
        // Keep half the process heap available for Android and transient buffers.
        long estimate=(long)mb*64*3072+(4L<<20);
        if (estimate>Runtime.getRuntime().maxMemory()/2) {
            status.setText("Test too large for this Android heap. Select a smaller physical budget.");
            return;
        }
        test.setText("Stop test");
        slider.setEnabled(false);
        choose.setEnabled(false);
        worker=new Thread(() -> {
            String result;
            try (HyperPool pool=new HyperPool(mb)) {
                result=pool.exhaust((pct,message) -> {
                    runOnUiThread(() -> { progress.setProgress(pct); status.setText(message); });
                    return true;
                });
            } catch (InterruptedException e) { result="Stopped"; }
            catch (OutOfMemoryError e) { result="Android heap exhausted. Reduce the physical budget."; }
            catch (Exception e) { result=e.toString(); }
            String label=result;
            runOnUiThread(() -> {
                worker=null;
                test.setText("Exhaustion Test");
                slider.setEnabled(true);
                choose.setEnabled(true);
                status.setText(label);
            });
        },"HyperRAM test");
        worker.start();
    }

    private void chooseApp() {
        PackageManager pm=getPackageManager();
        List<ResolveInfo> apps=pm.queryIntentActivities(
                new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER),0);
        List<ComponentName> components=new ArrayList<>();
        List<String> labels=new ArrayList<>();
        Collections.sort(apps,new ResolveInfo.DisplayNameComparator(pm));
        for (ResolveInfo info:apps) {
            ActivityInfo a=info.activityInfo;
            if (!a.exported || getPackageName().equals(a.packageName)) continue;
            components.add(new ComponentName(a.packageName,a.name));
            labels.add(info.loadLabel(pm)+"\n"+a.packageName);
        }
        new AlertDialog.Builder(this).setTitle("Launch with capacity details")
            .setItems(labels.toArray(new String[0]),(dlg,i) -> {
                Intent launch=Intent.makeMainActivity(components.get(i));
                launch.putExtra("HYPERRAM_HOST_BYTES",installed);
                launch.putExtra("HYPERRAM_PHYSICAL_MB",physical);
                launch.putExtra("HYPERRAM_PHYSICAL_BYTES",(long)physical*HyperPool.MB);
                launch.putExtra("HYPERRAM_FACTOR",HyperPool.FACTOR);
                launch.putExtra("HYPERRAM_MB",physical*HyperPool.FACTOR);
                launch.putExtra("HYPERRAM_BYTES",(long)physical*HyperPool.MB*HyperPool.FACTOR);
                try { startActivity(launch); }
                catch (RuntimeException error) { status.setText("This app could not be started."); }
            }).setNegativeButton("Cancel",null).show();
    }

    @Override protected void onDestroy() {
        if (worker!=null) worker.interrupt();
        super.onDestroy();
    }
}
