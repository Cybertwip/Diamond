// SPDX-License-Identifier: GPL-3.0-only
import android.app.Instrumentation;
import android.atl.ATLStubHits;
import android.os.Bundle;
import android.os.Looper;
import java.io.BufferedReader;
import java.io.FileInputStream;
import java.io.FileReader;
import java.io.PrintStream;
import java.lang.reflect.Field;
import java.security.MessageDigest;
import java.util.concurrent.atomic.AtomicIntegerArray;
import junit.framework.TestCase;
import junit.framework.TestSuite;

/** JUnit 3 runner for an isolated, instrumented ATL process. One class or Class#test per input line. */
public final class ContractRunner extends Instrumentation {
    private static Field field(String name) throws Exception {
        Field field = ATLStubHits.class.getDeclaredField(name);
        field.setAccessible(true);
        return field;
    }

    private static String frameworkDigest() throws Exception {
        for (String path : System.getProperty("java.class.path").split(":")) {
            if (!path.endsWith("/api-impl.jar")) continue;
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            try (FileInputStream in = new FileInputStream(path)) {
                byte[] buffer = new byte[65536];
                int n;
                while ((n = in.read(buffer)) > 0) digest.update(buffer, 0, n);
            }
            StringBuilder hash = new StringBuilder();
            for (byte b : digest.digest()) hash.append(Integer.toHexString(256 + (b & 255)).substring(1));
            return hash.toString();
        }
        throw new IllegalStateException("Missing api-impl.jar on java.class.path");
    }

    @Override public void onCreate(Bundle args) {
        // The GTK thread yields to GLib after a short burst. These standalone
        // tests drive MessageQueue.next() themselves and need a blocking queue.
        Thread worker = new Thread(() -> {
            try {
                Field main = Looper.class.getDeclaredField("sMainLooper");
                main.setAccessible(true);
                synchronized (Looper.class) {
                    main.set(null, null);
                    Looper.prepareMainLooper();
                }
                main(new String[] {System.getProperty("atl.contract.tests")});
            } catch (Throwable error) {
                error.printStackTrace();
                System.exit(1);
            }
        }, "Contract tests");
        worker.start();
        try {
            worker.join();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(e);
        }
    }

    public static void main(String[] args) {
        PrintStream out = System.out;
        int passed = 0, failed = 0;
        try (BufferedReader cases = new BufferedReader(new FileReader(args[0]))) {
            if (!ATLStubHits.ON) throw new IllegalStateException("Set ATL_STUB_HITS before starting ART");
            out.println("ATL-BUILD\t" + frameworkDigest());
            AtomicIntegerArray counts = (AtomicIntegerArray)field("counts").get(null);
            String[] names = (String[])field("names").get(null);
            Field top = field("top");
            int[] before = new int[names.length];
            boolean[] printed = new boolean[names.length];
            String line;
            while ((line = cases.readLine()) != null) {
                String[] select = line.split("#", 2);
                Class<? extends TestCase> type = Class.forName(select[0]).asSubclass(TestCase.class);
                TestSuite suite = new TestSuite(type);
                boolean found = false;
                for (int i = 0; i < suite.testCount(); ++i) {
                    TestCase test = (TestCase)suite.testAt(i);
                    if (select.length == 2 && !test.getName().equals(select[1])) continue;
                    found = true;
                    String id = type.getName() + "#" + test.getName();
                    out.println("ATL-TEST\t" + id);
                    int end = top.getInt(null);
                    for (int k = 0; k < end; ++k) before[k] = counts.get(k);
                    try {
                        test.runBare();
                    } catch (Throwable failure) {
                        out.println("ATL-FAIL\t" + id);
                        failure.printStackTrace(out);
                        failed++;
                        continue;
                    }
                    StringBuilder hits = new StringBuilder("ATL-PASS\t").append(id);
                    end = top.getInt(null);
                    for (int k = 0; k < end; ++k) {
                        if (counts.get(k) == before[k]) continue;
                        if (!printed[k]) {
                            out.println("ATL-NAME\t" + k + "\t" + names[k]);
                            printed[k] = true;
                        }
                        hits.append('\t').append(k);
                    }
                    out.println(hits);
                    passed++;
                }
                if (!found) throw new IllegalArgumentException("Unknown test " + line);
            }
            out.println("ATL-END\t" + passed + "\t" + failed);
        } catch (Throwable error) {
            error.printStackTrace(out);
            failed++;
        }
        out.flush();
        System.exit(failed == 0 && passed > 0 ? 0 : 1);
    }
}
