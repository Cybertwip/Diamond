package org.diamond.ram64;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.webkit.*;
import android.widget.Toast;
import java.io.*;
import java.nio.charset.StandardCharsets;

public final class MainActivity extends Activity {
    private WebView web;
    private String pending;
    private static final int SAVE = 1;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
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
            web.loadDataWithBaseURL("https://appassets.androidplatform.net/",out.toString("UTF-8"),"text/html","UTF-8",null);
        } catch (IOException err){throw new IllegalStateException(err);}
    }
    public final class Export {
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
    @Override protected void onDestroy(){web.destroy();super.onDestroy();}
}
