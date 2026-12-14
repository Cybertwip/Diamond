package org.diamond.ram64;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import java.net.Inet4Address;
import android.os.Bundle;
import android.webkit.*;
import android.widget.Toast;
import java.io.*;
import java.nio.charset.StandardCharsets;

public final class MainActivity extends Activity {
    private WebView web;
    private String pending;
    private NsdManager nsd;
    private NsdManager.DiscoveryListener search;
    private int generation;
    private void discoverHosts(int id){
        generation=id;
        if(search!=null){
            try{nsd.stopServiceDiscovery(search);}catch(IllegalArgumentException ignored){}
            search=null;
        }
        if(id<=0||nsd==null)return;
        search=new NsdManager.DiscoveryListener(){
            public void onStartDiscoveryFailed(String type,int code){}
            public void onStopDiscoveryFailed(String type,int code){}
            public void onDiscoveryStarted(String type){}
            public void onDiscoveryStopped(String type){}
            public void onServiceLost(NsdServiceInfo service){}
            public void onServiceFound(NsdServiceInfo service){
                nsd.resolveService(service,new NsdManager.ResolveListener(){
                    public void onResolveFailed(NsdServiceInfo info,int code){}
                    public void onServiceResolved(NsdServiceInfo info){
                        if(!(info.getHost() instanceof Inet4Address))return;
                        String ip=info.getHost().getHostAddress();
                        runOnUiThread(()->{
                            if(generation==id)web.evaluateJavascript(
                                "window.ram64Found('"+ip+"',"+info.getPort()+","+id+")",null);
                        });
                    }
                });
            }
        };
        nsd.discoverServices("_power-ram64._tcp",NsdManager.PROTOCOL_DNS_SD,search);
    }
    private static final int SAVE = 1;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        nsd=getSystemService(NsdManager.class);
        web = new WebView(this);
        setContentView(web);
        web.setOnApplyWindowInsetsListener((view,insets)->{
            view.setPadding(insets.getSystemWindowInsetLeft(),insets.getSystemWindowInsetTop(),
                            insets.getSystemWindowInsetRight(),insets.getSystemWindowInsetBottom());
            return insets;
        });
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        web.addJavascriptInterface(new Export(),"RAM64Android");
        web.setWebViewClient(new WebViewClient(){
            @Override public boolean shouldOverrideUrlLoading(WebView view,WebResourceRequest request){return true;}
        });
        try(InputStream source=getAssets().open("index.html");ByteArrayOutputStream out=new ByteArrayOutputStream()){
            byte[] buf=new byte[8192];
            for(int n;(n=source.read(buf))>0;)out.write(buf,0,n);
            // Bundle-only page. Keep ws:// for the strictly bounded LAN math channel.
            web.loadDataWithBaseURL("http://127.0.0.1/",out.toString("UTF-8"),"text/html","UTF-8",null);
        } catch (IOException err){throw new IllegalStateException(err);}
    }
    public final class Export {
        @JavascriptInterface public void discover(int id){
            runOnUiThread(()->{if(!isDestroyed())discoverHosts(id);});
        }
        @JavascriptInterface public void exportCSV(String data){
            runOnUiThread(()->{
                pending=data;
                Intent intent=new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("text/csv").putExtra(Intent.EXTRA_TITLE,"RAM64.csv");
                startActivityForResult(intent,SAVE);
            });
        }
    }
    @Override protected void onActivityResult(int request,int result,Intent data){
        super.onActivityResult(request,result,data);
        if(request!=SAVE)return;
        String text=pending;
        pending=null;
        if(result!=RESULT_OK || data==null || data.getData()==null || text==null)return;
        Uri location=data.getData();
        new Thread(()->{
            try(OutputStream file=getContentResolver().openOutputStream(location,"wt")){
                if(file==null)throw new IOException();
                file.write(text.getBytes(StandardCharsets.UTF_8));
            }catch(IOException err){runOnUiThread(()->Toast.makeText(this,"Export failed",Toast.LENGTH_LONG).show());}
        }).start();
    }
    @Override protected void onDestroy(){discoverHosts(0);web.destroy();super.onDestroy();}
}
