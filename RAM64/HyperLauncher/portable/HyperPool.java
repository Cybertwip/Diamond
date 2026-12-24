// SPDX-License-Identifier: MPL-2.0
package org.diamond.hyperram;

import java.util.Arrays;
import java.util.Locale;
import java.util.zip.DataFormatException;
import java.util.zip.Deflater;
import java.util.zip.Inflater;

/** Single-owner store shared by desktop sessions and Android. */
public final class HyperPool implements AutoCloseable {
    public static final int MB = 1 << 20, BLOCK = 256 << 10, FACTOR = 16;
    public static final int MIN = 16, MAX = 1 << 20;
    public final long physical, capacity;
    private final byte[][] pages;
    private final Deflater encoder = new Deflater(Deflater.BEST_SPEED, true);
    private final Inflater decoder = new Inflater(true);
    private final byte[] encoded = new byte[BLOCK];
    public long stored, written, verified;
    public int count;

    public HyperPool(int mb) {
        if (mb < MIN || mb > MAX) throw new IllegalArgumentException("Invalid physical budget");
        physical = (long)mb * MB;
        capacity = FACTOR * physical;
        pages = new byte[(int)(capacity / BLOCK)][];
    }

    public static String size(long bytes) {
        if (bytes < MB) return bytes == 0 ? "0 B" : (bytes / 1024) + " KB";
        if (bytes % (1024L*MB) == 0) return (bytes / (1024L*MB)) + " GB";
        return (bytes / MB) + " MB";
    }
    public static String headline(long mb) {
        return size(mb*MB) + " physical  ×  16  =  " + size(mb*MB*FACTOR) + " Hyper RAM";
    }
    public static int budget(int progress, int max) {
        if (progress == 1000) return max;
        double value = MIN * Math.pow((double)max / MIN, progress/1000.0);
        int step = value<128 ? 1 : value<1024 ? 8 : value<8192 ? 64 : 256;
        return Math.min(max,(int)Math.round(value/step)*step);
    }
    public static int initial(int max) {
        return max <= 64 ? 1000 : (int)Math.round(1000*Math.log(64.0/MIN)/Math.log((double)max/MIN));
    }

    // Update atomically. A capacity or payload failure preserves the old block.
    public boolean put(int index, byte[] bytes) {
        if (index < 0 || index >= pages.length || bytes.length != BLOCK) return false;
        encoder.reset();
        encoder.setInput(bytes);
        encoder.finish();
        int n=encoder.deflate(encoded);
        boolean raw = !encoder.finished() || n >= BLOCK;
        if (raw) n=BLOCK;
        byte[] old=pages[index];
        long next=stored+n-(old==null ? 0 : old.length);
        if (next > physical) return false;
        pages[index]=Arrays.copyOf(raw ? bytes : encoded,n);
        if (old == null) count++;
        stored=next;
        return true;
    }

    public boolean read(int index, byte[] dst) {
        if (index < 0 || index >= pages.length || dst.length != BLOCK) return false;
        byte[] src=pages[index];
        if (src==null) { Arrays.fill(dst,(byte)0); return true; }
        if (src.length==BLOCK) { System.arraycopy(src,0,dst,0,BLOCK); return true; }
        decoder.reset();
        decoder.setInput(src);
        try {
            return decoder.inflate(dst)==BLOCK && decoder.finished();
        } catch (DataFormatException e) { return false; }
    }

    public boolean trim(int index) {
        if (index < 0 || index >= pages.length) return false;
        if (pages[index]!=null) {
            stored-=pages[index].length;
            pages[index]=null;
            count--;
        }
        return true;
    }

    public interface Progress { boolean update(int percent,String status); }

    private static void pattern(int block,byte[] data) {
        long x=(block+1)*0x9e3779b97f4a7c15L;
        for (int i=0;i<256;i++) {
            x^=x>>>12; x^=x<<25; x^=x>>>27;
            data[i]=(byte)(x*0x2545f4914f6cdd1dL);
        }
        for (int n=256;n<BLOCK;n*=2) System.arraycopy(data,0,data,n,n);
    }

    public String exhaust(Progress progress) throws InterruptedException {
        byte[] expected=new byte[BLOCK], actual=new byte[BLOCK];
        int last=-1;
        for (int phase=0;phase<2;phase++) {
            for (int i=0;i<pages.length;i++) {
                if (Thread.interrupted()) throw new InterruptedException();
                pattern(i,expected);
                if (phase==0) {
                    if (!put(i,expected)) throw new IllegalStateException("Physical budget exhausted");
                    written+=BLOCK;
                } else {
                    if (!read(i,actual) || !Arrays.equals(expected,actual))
                        throw new IllegalStateException("Mismatch at block "+i);
                    verified+=BLOCK;
                }
                int percent=(int)(50*(written+verified)/capacity);
                if (percent!=last) {
                    String state=(phase==0 ? "Writing " : "Verifying ")+size(phase==0 ? written : verified)
                        +" / "+size(capacity)+"   ·   "+size(stored)+" stored";
                    if (!progress.update(percent,state)) throw new InterruptedException();
                    last=percent;
                }
            }
            if (phase==0 && (count!=pages.length || put(count,expected)))
                throw new IllegalStateException("Overflow check failed");
        }
        return String.format(Locale.ROOT,"Passed  ·  %s verified  ·  %s stored  ·  overflow refused",
                size(verified),size(stored));
    }
    public void close() {
        encoder.end();
        decoder.end();
        Arrays.fill(pages,null);
    }
}
