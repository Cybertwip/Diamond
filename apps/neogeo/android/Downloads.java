package com.cybertwip.neogeo;
import android.content.*;
import android.database.*;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import java.io.*;

public final class Downloads extends ContentProvider {
    static final String MIME = "application/vnd.android.package-archive";
    public boolean onCreate(){ return true; }
    public String getType(Uri uri){ return MIME; }
    private File file(Uri uri) {
        String name=uri.getLastPathSegment();
        if(name==null||!name.matches("[a-z0-9-]+-[0-9]+\\.apk")) throw new IllegalArgumentException();
        return new File(getContext().getCacheDir(), name);
    }
    public ParcelFileDescriptor openFile(Uri uri,String mode) throws FileNotFoundException {
        if (!"r".equals(mode)) throw new FileNotFoundException();
        return ParcelFileDescriptor.open(file(uri),ParcelFileDescriptor.MODE_READ_ONLY);
    }
    public Cursor query(Uri uri,String[] columns,String selection,String[] args,String order) {
        File f=file(uri);
        MatrixCursor row=new MatrixCursor(new String[]{OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE});
        row.addRow(new Object[]{f.getName(),f.length()});return row;
    }
    public int delete(Uri uri,String s,String[] args){ throw new UnsupportedOperationException(); }
    public int update(Uri uri,ContentValues values,String s,String[] args){ throw new UnsupportedOperationException(); }
    public Uri insert(Uri uri,ContentValues values){ throw new UnsupportedOperationException(); }
}
