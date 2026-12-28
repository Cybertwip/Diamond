package android.net.ssl;

import com.android.org.conscrypt.OpenSSLSocketImpl;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.Objects;
import javax.net.ssl.SSLSocket;

public class SSLSockets {
    private SSLSockets() {}

    // The wolfJSSE provider is installed at runtime and is not a framework
    // build dependency. Load the boot provider, never a same-named APK class.
    private static final Method SET_TICKETS = ticketMethod();

    private static Method ticketMethod() {
        try {
            Class<?> type = Class.forName("com.wolfssl.provider.jsse.WolfSSLSocket", false, null);
            return type.getMethod("setUseSessionTickets", boolean.class);
        } catch (ReflectiveOperationException | LinkageError ignored) {
            return null;
        }
    }

    public static boolean isSupportedSocket(SSLSocket socket) {
        return socket instanceof OpenSSLSocketImpl
                || (SET_TICKETS != null && SET_TICKETS.getDeclaringClass().isInstance(socket));
    }

    private static void checkSupported(SSLSocket socket) {
        if (!isSupportedSocket(socket))
            throw new IllegalArgumentException("Unsupported TLS socket: " + socket.getClass().getName());
    }

    public static void setUseSessionTickets(SSLSocket socket, boolean useSessionTickets) {
        checkSupported(socket);
        if (socket instanceof OpenSSLSocketImpl) {
            ((OpenSSLSocketImpl) socket).setUseSessionTickets(useSessionTickets);
            return;
        }
        try {
            SET_TICKETS.invoke(socket, useSessionTickets);
        } catch (IllegalAccessException e) {
            throw new IllegalStateException(e);
        } catch (InvocationTargetException e) {
            if (e.getCause() instanceof RuntimeException) throw (RuntimeException) e.getCause();
            throw new IllegalStateException(e.getCause());
        }
    }

    public static void setEchConfigList(SSLSocket socket, EchConfigList echConfigList) {
        checkSupported(socket);
        Objects.requireNonNull(echConfigList);
        throw new UnsupportedOperationException("TLS provider has no ECH support");
    }
}
