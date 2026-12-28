/*
 * Copyright (C) 2017 The Android Open Source Project
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package android.util;


import android.annotation.IntDef;
import android.annotation.NonNull;
import android.annotation.SystemApi;
import android.app.ActivityThread;
import android.content.Context;
import android.content.pm.PackageManager;
import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.Process;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.Objects;



import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;

/**
 * StatsLog provides an API for developers to send events to statsd. The events can be used to
 * define custom metrics inside statsd.
 */
// TODO(b/375040589) Can't use ravenwood annotations on public mainline APIs?
// for now we use the policy text file instead.
//@android.ravenwood.annotation.RavenwoodKeepWholeClass
public final class StatsLog {

    private static final int APP_BREADCRUMB_REPORTED = 47;
    private static final int BINARY_PUSH_STATE_CHANGED = 102;
    private static final int STATS_EVENT_TAG = 1937006964;
    private static final int MAX_PAYLOAD = 4068;
    private static final byte LOG_ID_STATS = 5;

    /**
     * Annotation ID constant for logging UID field.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_IS_UID = 1;

    /**
     * Annotation ID constant to indicate logged atom event's timestamp should be truncated.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_TRUNCATE_TIMESTAMP = 2;

    /**
     * Annotation ID constant for a state atom's primary field.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_PRIMARY_FIELD = 3;

    /**
     * Annotation ID constant for state atom's state field.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_EXCLUSIVE_STATE = 4;

    /**
     * Annotation ID constant to indicate the first UID in the attribution chain
     * is a primary field.
     * Should only be used for attribution chain fields.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_PRIMARY_FIELD_FIRST_UID = 5;

    /**
     * Annotation ID constant to indicate which state is default for the state atom.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_DEFAULT_STATE = 6;

    /**
     * Annotation ID constant to signal all states should be reset to the default state.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_TRIGGER_STATE_RESET = 7;

    /**
     * Annotation ID constant to indicate state changes need to account for nesting.
     * This should only be used with binary state atoms.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_STATE_NESTED = 8;

    /**
     * Annotation ID constant to indicate the restriction category of an atom.
     * This annotation must only be attached to the atom id. This is an int annotation.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_RESTRICTION_CATEGORY = 9;

    /**
     * Annotation ID to indicate that a field of an atom contains peripheral device info.
     * This is a bool annotation.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_FIELD_RESTRICTION_PERIPHERAL_DEVICE_INFO = 10;

    /**
     * Annotation ID to indicate that a field of an atom contains app usage information.
     * This is a bool annotation.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_FIELD_RESTRICTION_APP_USAGE = 11;

    /**
     * Annotation ID to indicate that a field of an atom contains app activity information.
     * This is a bool annotation.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_FIELD_RESTRICTION_APP_ACTIVITY = 12;

    /**
     * Annotation ID to indicate that a field of an atom contains health connect information.
     * This is a bool annotation.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_FIELD_RESTRICTION_HEALTH_CONNECT = 13;

    /**
     * Annotation ID to indicate that a field of an atom contains accessibility information.
     * This is a bool annotation.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_FIELD_RESTRICTION_ACCESSIBILITY = 14;

    /**
     * Annotation ID to indicate that a field of an atom contains system search information.
     * This is a bool annotation.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_FIELD_RESTRICTION_SYSTEM_SEARCH = 15;

    /**
     * Annotation ID to indicate that a field of an atom contains user engagement information.
     * This is a bool annotation.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_FIELD_RESTRICTION_USER_ENGAGEMENT = 16;

    /**
     * Annotation ID to indicate that a field of an atom contains ambient sensing information.
     * This is a bool annotation.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_FIELD_RESTRICTION_AMBIENT_SENSING = 17;

    /**
     * Annotation ID to indicate that a field of an atom contains demographic classification
     * information. This is a bool annotation.
     *
     * The ID is a byte since StatsEvent.addBooleanAnnotation() and StatsEvent.addIntAnnotation()
     * accept byte as the type for annotation ids to save space.
     *
     * @hide
     */
    @SystemApi
    public static final byte ANNOTATION_ID_FIELD_RESTRICTION_DEMOGRAPHIC_CLASSIFICATION = 18;


    /** @hide */
    @IntDef(prefix = { "RESTRICTION_CATEGORY_" }, value = {
            RESTRICTION_CATEGORY_DIAGNOSTIC,
            RESTRICTION_CATEGORY_SYSTEM_INTELLIGENCE,
            RESTRICTION_CATEGORY_AUTHENTICATION,
            RESTRICTION_CATEGORY_FRAUD_AND_ABUSE})
    @Retention(RetentionPolicy.SOURCE)
    public @interface RestrictionCategory {}

    /**
     * Restriction category for atoms about diagnostics.
     *
     * @hide
     */
    @SystemApi
    public static final int RESTRICTION_CATEGORY_DIAGNOSTIC = 1;

    /**
     * Restriction category for atoms about system intelligence.
     *
     * @hide
     */
    @SystemApi
    public static final int RESTRICTION_CATEGORY_SYSTEM_INTELLIGENCE = 2;

    /**
     * Restriction category for atoms about authentication.
     *
     * @hide
     */
    @SystemApi
    public static final int RESTRICTION_CATEGORY_AUTHENTICATION = 3;

    /**
     * Restriction category for atoms about fraud and abuse.
     *
     * @hide
     */
    @SystemApi
    public static final int RESTRICTION_CATEGORY_FRAUD_AND_ABUSE = 4;

    private StatsLog() {
    }

    public static void write(@NonNull final StatsEvent statsEvent) {
        sendEvent(statsEvent);
    }

    private static boolean sendEvent(StatsEvent event) {
        try {
            return send(event.getBytes(), event.getNumBytes());
        } finally {
            event.release();
        }
    }

    static StatsEvent breadcrumb(int label, int state) {
        return StatsEvent.newBuilder().setAtomId(APP_BREADCRUMB_REPORTED)
                .writeInt(Process.myUid()).addBooleanAnnotation(ANNOTATION_ID_IS_UID, true)
                .writeInt(label).writeInt(state).usePooledBuffer().build();
    }

    public static boolean logStart(int label) {
        return sendEvent(breadcrumb(label, 3));
    }

    public static boolean logStop(int label) {
        return sendEvent(breadcrumb(label, 2));
    }

    public static boolean logEvent(int label) {
        return sendEvent(breadcrumb(label, 1));
    }

    // The experiment IDs are a repeated int64 field (field number 1) in the nested proto.
    static byte[] experiments(long[] ids) {
        ByteArrayOutputStream proto = new ByteArrayOutputStream();
        for (long id : ids) {
            proto.write(8);
            while ((id & ~127L) != 0) {
                proto.write(((int) id & 127) | 128);
                id >>>= 7;
            }
            proto.write((int) id);
        }
        return proto.toByteArray();
    }

    public static boolean logBinaryPushStateChanged(@NonNull String trainName, long trainVersionCode, int options,
            int state, @NonNull long[] experimentIds) {
        Context app = ActivityThread.currentApplication();
        if (app.checkSelfPermission("android.permission.DUMP") != PackageManager.PERMISSION_GRANTED
                || app.checkSelfPermission("android.permission.PACKAGE_USAGE_STATS") != PackageManager.PERMISSION_GRANTED)
            throw new SecurityException("Requires DUMP and PACKAGE_USAGE_STATS");
        return sendEvent(StatsEvent.newBuilder().setAtomId(BINARY_PUSH_STATE_CHANGED)
                .writeString(trainName).writeLong(trainVersionCode)
                .writeBoolean((options & 1) != 0).writeBoolean((options & 2) != 0)
                .writeBoolean((options & 4) != 0).writeInt(state).writeByteArray(experiments(experimentIds))
                .writeInt(0).writeInt(0).writeBoolean(false).usePooledBuffer().build());
    }

    public static void writeRaw(@NonNull byte[] buffer, int size) {
        send(buffer, size);
    }

    // libstatssocket sends one datagram with a packed android_log_header_t, the
    // stats event tag and the exact event bytes (without any unused pool capacity).
    static byte[] packet(byte[] data, int size, int tid, long nowMillis) {
        int length = Math.min(size, MAX_PAYLOAD - Integer.BYTES);
        return ByteBuffer.allocate(15 + length).order(ByteOrder.LITTLE_ENDIAN)
                .put(LOG_ID_STATS).putShort((short) tid)
                .putInt((int) (nowMillis / 1000)).putInt((int) (nowMillis % 1000) * 1000000)
                .putInt(STATS_EVENT_TAG).put(data, 0, length).array();
    }

    private static boolean send(byte[] buffer, int size) {
        Objects.requireNonNull(buffer);
        if (size < 0 || size > buffer.length) throw new IllegalArgumentException("Invalid stats event length");
        if (!new java.io.File("/dev/socket/statsdw").canWrite()) return false;
        try (LocalSocket socket = new LocalSocket(LocalSocket.SOCKET_DGRAM)) {
            socket.connect(new LocalSocketAddress("statsdw", LocalSocketAddress.Namespace.RESERVED));
            Os.fcntlInt(socket.getFileDescriptor(), OsConstants.F_SETFL, OsConstants.O_NONBLOCK);
            byte[] data = packet(buffer, size, Process.myTid(), System.currentTimeMillis());
            return Os.write(socket.getFileDescriptor(), data, 0, data.length) == data.length;
        } catch (ErrnoException | IOException unavailable) {
            // No local statsd or a full receive queue. Never block the calling app.
            return false;
        }
    }
}
