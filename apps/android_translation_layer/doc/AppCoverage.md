# Android app coverage

Use the J36 Ultra ARM build with 5,453 instrumented Java methods as the initial
inventory. Preserve its `stub-hits.tsv` before rebuilding. A method's identity is
its class, name and JVM descriptor. IDs describe one build only.

## Coverage checkpoint

The unchanged detector lists **3,421 candidates**, down 2,032 from the
original inventory. Of the original signatures, 2,141 left the table and
109 new ones entered it. Anonymous classes can change numbers between
compiles.

**2,835 match Android 16** on signature, selected access flags and the
checked bytecode instructions. The other **586** include 371 different
bodies and 215 methods without a stable reference match. Their expected
behavior, platform limits and individual JUnit tests are recorded in
[`contracts.tsv`](../tools/coverage/contracts.tsv). All 586 were exercised
by their cited tests under ARM ART, leaving **0 unresolved signatures in
this inventory** after review. The bytecode comparison alone still returns
586. All 3,421 candidates retain runtime instrumentation.

| Package prefix | Original | Current | Identical | Verified by test | Unresolved |
| --- | ---: | ---: | ---: | ---: | ---: |
| `android.media.` | 875 | 456 | 409 | 47 | 0 |
| `android.app.` | 772 | 310 | 248 | 62 | 0 |
| `android.view.` | 580 | 363 | 331 | 32 | 0 |
| `android.net.` | 399 | 234 | 163 | 71 | 0 |
| `android.content.` | 272 | 127 | 105 | 22 | 0 |
| `android.telephony.` | 262 | 202 | 169 | 33 | 0 |
| `android.os.` | 222 | 95 | 63 | 32 | 0 |
| `android.widget.` | 195 | 146 | 119 | 27 | 0 |

The table includes expected callbacks, required exceptions, ATL-only
interfaces and unavailable-service responses. A passing test of an absent
USB service says nothing about transfers with a physical device. Missing
classes, partial implementations, JNI gaps and application workflows need
separate testing.

### Reproducing the inventory

Use JDK 21 from the repository root. Set `ATL_BUILD` to the translation
layer's Meson build directory and `BASELINE` to the original detector table.
Use the uninstrumented `src/api-impl/hax.jar` and the matching
`stub-hits.tsv`. Store the
[Android 16 reference archive](https://repo.maven.apache.org/maven2/org/robolectric/android-all/16-robolectric-13921718-2/android-all-16-robolectric-13921718-2.jar)
as `android-all-16.jar` under the staging directory below. The comparison
checks its SHA-512 digest and reads class files with ASM. The archive is
only for host analysis and stays out of the firmware.

```sh
a=apps/android_translation_layer
c=build/stage/j36-ultra/atl-contracts
libs='apps/apk-starter/native/jars/*'
reports=build/stage/reports/arm/j36-ultra
mkdir -p "$c" "$reports"
javac -cp "$libs" -d "$c" "$a/tools/jni_upcall_gen/src/StubHitsInstrumenter.java" \
    "$a"/tools/coverage/CompareDefaults*.java
java -cp "$c:$libs" CompareDefaultsTest
java -cp "$c:$libs" CompareDefaults "$ATL_BUILD/src/api-impl/hax.jar" \
    "$c/android-all-16.jar" "$c/current.tsv" "$ATL_BUILD/stub-hits.tsv"
python3 -B "$a/tools/coverage/inventory_report.py" "$ATL_BUILD/stub-hits.tsv" \
    "$c/current.tsv" "$reports/android-coverage-$(date +%Y%m%d-%H%M%S)" --baseline "$BASELINE"
```

The comparison rejects a stale detector table. It leaves anonymous classes,
field reads, most calls and unsupported instructions for review. Every
report preserves the original table, lists signatures added and removed,
and writes a separate `unresolved.tsv` with one entry per overload. A
default callback or a required exception can legitimately remain in the
raw count.

### Reproducing the contract checks

Build the test DEX separately from the shipping runtime. Use the same
unmodified framework JAR as the comparison and the Android runtime
build's `core-all_classes.jar`, `core-junit_classes.jar` and `dx.jar`.
For the following commands, `ART_JARS` points to those three files.

```sh
python3 -B "$a/tools/coverage/test_inventory_report.py"
python3 -B "$a/tools/coverage/build_contracts.py" "$ATL_BUILD/src/api-impl/hax.jar" \
    "$ART_JARS/core-all_classes.jar" "$ART_JARS/core-junit_classes.jar" "$ART_JARS/dx.jar" "$c/tests"
```

Use a disposable guest and a private writable app data directory.
Install `test_runner.jar` beside the instrumented `api-impl.jar` in the
guest only. Copy `cases.txt` to `/tmp/cases.txt`. Launch an empty test
APK with a valid manifest and no activities using the normal ATL
environment, display, and native libraries. The example assumes
`/tmp/diamond-coverage.apk`. The runner assigns a blocking main queue
to its test thread for the lifetime of this process and exits on completion.

```sh
ATL_STUB_HITS=/tmp/contract-hits.tsv android-translation-layer /tmp/diamond-coverage.apk \
    --instrument ContractRunner --sdk-int 36 -X -Datl.contract.tests=/tmp/cases.txt \
    -X -Xnoimage-dex2oat -X -Xusejit:false > /tmp/contracts.log 2>&1
```

Copy the log to `$c/contracts.log` and the exact instrumented framework
from the guest to `$c/api-impl.jar`. Then run the report on the host.

```sh
python3 -B "$a/tools/coverage/inventory_report.py" "$ATL_BUILD/stub-hits.tsv" \
    "$c/current.tsv" "$reports/android-coverage-$(date +%Y%m%d-%H%M%S)" --baseline "$BASELINE" \
    --contracts "$a/tools/coverage/contracts.tsv" --results "$c/contracts.log" --framework "$c/api-impl.jar"
```

The report checks the framework digest, the signature and detector label
for each observed ID, and completion of every started test. Each reviewed
signature needs a call during its named passing test. A missing call stays
in `unresolved.tsv`. A failed or incomplete run, a stale catalog entry or
a mismatched build stops verification. `verified.tsv` records the accepted
contracts and `results.tsv` preserves the runner events. Counters are
process-wide, so a hit can come from a callback on another thread.
The contract and assertions still need human review when behavior changes.

### Runtime checks

The 3,421-candidate contract run passed **163 tests** on a disposable
ARMhf guest. The catalog names 158 tests in 60 classes. Five additional
checks cover locale handling, address links, key storage, a missing
package icon and WebP icon layers. The seven host report tests also
passed. The broad regression suite at the 3,489-candidate checkpoint passed **652 tests across 134 classes**
under emulated ARMhf ART in the isolated Linux VM. The harness combined
the framework DEX with a test runtime, selected rebuilt JNI objects,
a virtual display and a PCM test device. The suite covers the local
Binder contract of `DynamiteMeasurementManager`, keyboard maps and
chooser parcel round trips. Backup tests check size estimates and file
selection. They do not exercise a backup transport.

At the 4,014-candidate checkpoint a separate GTK test submitted 128 frames from a
worker thread and checked empty frames, texture replacement, buffer size
changes and detachment. The native window implementation also compiled
for ARMhf. A full board build and physical device tests are still pending.

Widget tests exercise full and partial updates with an Android TextView.
They check that a replacement action calls the text watcher only once,
that another widget retains its original value, and that a custom setter
cannot be invoked through a parcel. The runtime can carry RemoteCompose
drawing instructions but lacks a player for them.

The earlier 5,265-candidate build passed 205 ARM tests with normal
permissions and again with `MANAGE_EXTERNAL_STORAGE` denied. The display
uses the active GDK monitor's refresh rate and falls back to 60 Hz when
timing is unavailable. The presentation deadline is estimated at one
refresh interval.

SurfaceView now sends completed render nodes to the window renderer.
When several frames arrive before the UI thread runs, only the latest
pending canvas is presented. Fixed buffer sizes apply to drawing and
native window size queries. Returning to layout sizing restores view
dimensions. A virtual display can check frame ordering and lifecycle,
but frame rate and latency require measurement on the J36.

## Native game startup and drawing

The J36 crash trace for Angry Birds Classic pointed to the call into a
native library's constructor array. The ARM loader had replaced in-place
relative addends with the library base. An ARM test library with ordered
constructors, a Thumb function pointer, a data pointer and a destructor
reproduced the crash with ordinary REL and Android packed relocations.
Both formats and RELR passed with the updated loader. Verify the original
game on the J36 after installing the rebuilt Android runtime.

A subsequent offline ARM replay of Angry Birds Classic 8.0.3 exposed
two more ABI mismatches. The 32-bit NDK reads a stream's file descriptor
at offset 14. Passing a native glibc stream produced a bad descriptor
while syncing the registry. The graphics thread then faulted inside `modf`
because Android and Linux ARMhf pass the output pointer in different
registers. With both changes, the game wrote its registry, reported a
render and proceeded through asset loading.

An EGL swap could still leave the GTK widget blank. GTK without GL
returned no context and the old code exhausted its three buffers. With
GLX the graphics driver could fault while importing an EGL image. Each
idle callback now receives the buffer for its specific frame. The renderer
keeps the first frame of each buffer until GTK establishes whether it
can share the image. A widget without a compatible EGL display receives
a memory texture. The offline ARM replay advanced from the Rovio splash
screen to the game's loading screen. Interactive play and network
downloads still need a device check.

`test/native/EglPresentationTest.c` runs under X11 with a detached
SurfaceView. It queues two differently colored frames per GTK dispatch
for eight cycles, checks the resulting pixels, and verifies cleanup.

The ARMhf `arm_libc` test in `bionic_translation` calls the compatibility
libraries with Android prototypes. It checks file offsets and metadata,
the descriptor read by older NDK code, floating-point calling conventions,
signal masks and actions, jump buffers, timed waits and both versions of
`strerror_r`. Run it with
`meson test -C "$BIONIC_BUILD" arm_libc` on an ARMhf glibc worker.
The host can use 64-bit file offsets and time even though the Android
interfaces take 32-bit offsets and two-word deadlines.

In a fresh offline launch of WhatsApp 2.25.20.13, glibc wrote outside
the guest's signal set during Breakpad initialization. A second abort
occurred when saving the ANR detector's jump buffer. The ARM wrappers
keep both objects within the guest allocation. Both detectors and
`libwhatsapp.so` loaded in a replay. A subsequent abort in
`UtilityContext` traced to Android libc++ interpreting the GNU
`strerror_r` string pointer as a POSIX error code. The bridge now
exports the POSIX and GNU entry points separately. With these changes
and the corrected thread deadlines, the launch reached
`com.whatsapp.registration.EULA.onResume` and gained focus. The captured
frame showed the welcome screen and language picker. The Amharic name
had missing glyphs in the guest. No network, sign-in or acceptance of
terms was involved.

The bundled Aurora Store reached `onResume`, gained focus and displayed
its welcome screen with the rebuilt framework and GLX in an offline
ARM guest. The device's
on-launch failure was not reproduced in that environment. Keep the
installed profile and collect a fresh `diamond-debug media` log after a
failing launch on the J36.

The build places uncompressed, four-byte-aligned DEX entries before bulk
resources in the runtime JARs. This adds about 14 MiB to the uncompressed
runtime. ART can map these entries directly from the read-only image.
The launcher reads ahead the core class tables before the framework, within
the existing 24 MiB budget. Signed APKs keep their original layout.

All six `Canvas.quickReject` overloads now use the active clip and transform.
The bounds include partially covered pixels. For perspective transforms and
inverse paths the canvas keeps potentially visible drawing. Matrix and clip
queries preserve the bitmap's generation so repeated queries can reuse its
cached texture. The three `Debug.getNativeHeap*` methods report the process
allocator's live, free and total bytes, including directly mapped allocations.

GSK and Cairo defer creating drawing callbacks until compositing requires
them. A host benchmark with a substitute JNI renderer measured plain
rectangle drawing at zero bytes allocated per call, down from 64 bytes,
and one paint style lookup instead of three. Check frame timing and launch
latency on the J36 separately.

## Storage and APK staging

Volume snapshots, free space, cache queries and download paths follow the
app profile on the SD card. Registered listeners share a poller per storage
manager until the last listener unregisters. Cache accounting skips symbolic
links and counts external cache once. The tests use isolated writable,
read-only and space-limited filesystems.

[Installer writes](https://developer.android.com/reference/android/content/pm/PackageInstaller.Session#openWrite(java.lang.String,long,long))
resume at the supplied offset within the complete file. The installer
[reserves space](https://developer.android.com/reference/android/os/storage/StorageManager#allocateBytes(java.io.FileDescriptor,long))
before returning a stream. When the filesystem rejects the reservation as
unsupported, the installer sets the logical length and checks subsequent
writes for errors. A full filesystem still fails the write. Outstanding
writers prevent commit across all handles to the same session. Abandoning
the session closes them.

## Activity and installer results

Activity, fragment, permission and picker results now track their recipient
through recreation. Pending intents honor cancellation, one-shot delivery
and immutable data when starting activities or sending installation status.
The installer checkpoint removed `PendingIntent.isForegroundService()`
from the detector inventory. The other fixes covered behavior it missed.
The tests exercised status delivery to both activity results and broadcast
receivers, duplicate confirmation, abandonment, a canceled receiver and
invalid or missing APKs. They did not install software.

Before relying on store installs, check a successful APK and split install,
cancel at the confirmation dialog and retry on the J36. Confirm the store
receives one final status per session and the UI remains responsive during
the installer prompt. Cross-process delivery and recovery after process
death remain unverified.

## WebView navigation

WebView now forwards visited URLs, reloads, title changes, redirects and
user gestures. Stopping or replacing a load invalidates outstanding
interception results. History queries and snapshots share the same limits
after clearing history or reusing a widget. A failed save clears the old
session in a reused bundle. Per-view pause and resume suspend CSS animations
independently of scrollbar settings. JavaScript timers keep running.

The separate `pauseTimers()` call defers JavaScript function callbacks
and animation frames across live WebViews. It covers the top document
and accessible same-origin frames. On resume, missed ticks of the same
interval produce a single callback. WebKit retains control of string
timers, cross-origin frames and workers.

The Java tests deliver events directly. The ARM native tests use controlled
history entries. WebKit's page process could not create its sandbox namespace
in the validation VM. On the J36, check links, redirects, Back, Forward,
reload and activity recreation with a live page. Restoring filtered sessions
and pages loaded through `loadDataWithBaseURL()` remains unsupported.

## Streaming audio

The [AudioTrack builder](https://developer.android.com/reference/android/media/AudioTrack.Builder)
now defaults to streaming PCM and fills in missing format and buffer settings.
The [streaming start threshold](https://developer.android.com/reference/android/media/AudioTrack#getStartThresholdInFrames())
defaults to the negotiated buffer capacity. ALSA holds prefilled data until
playback is requested and the threshold is reached. Lowering the threshold
can start an already filled stream. Playback timestamps wait for the PCM
to run. Release interrupts waiting writers before closing the handle.

Six signatures left the inventory. Two control the threshold and one records
the performance hint in the configured attributes. The other three now report
unavailable operations on PCM tracks according to the
[Android playback API](https://developer.android.com/reference/android/media/AudioTrack).
The ALSA mixer offers neither hardware offload nor multi-stream presentation
selection. It reports the normal performance mode for both hints.

## Static audio

Three more signatures left the inventory. Static tracks keep their samples
across playback and use a separate ALSA queue. Each write replaces the
beginning of the sample buffer. Playback waits for the first complete frame.

- [Loop points](https://developer.android.com/reference/android/media/AudioTrack#setLoopPoints(int,int,int))
  support finite repeats and continuous playback. A finite loop finishes by
  playing the rest of the buffer. The
  [minimum loop length](https://android.googlesource.com/platform/frameworks/av/+/ad3af33/include/private/media/AudioTrackShared.h)
  is 16 frames.
- [Seeking](https://developer.android.com/reference/android/media/AudioTrack#setPlaybackHeadPosition(int))
  changes the source position and preserves the cumulative frame counter.
  A seek to or beyond the loop end disables looping.
- [Reloading](https://developer.android.com/reference/android/media/AudioTrack#reloadStaticData())
  rewinds the sample and resets the counter. Stopping also clears the loop.
  Pause uses the ALSA delay to keep unplayed frames available for resume.

## Audio validation

`AudioTrackTest` uses the ALSA plugin in `test/alsa/track_output.c`. For an
isolated ARMhf build of the JNI code, keep Meson's forced include of
`src/api-impl-jni/atl_jni_arm.h`. The write methods pass a float before
the blocking flag, so an ABI mismatch changes whether the write waits.

Build the plugin for the test runtime with `-DPIC -fPIC -shared` and `-lasound` in
`build/stage/atl/coverage/`. In the test process only, set `ALSA_CONFIG_PATH`
to a configuration like this one, using the plugin path inside the test environment.

```text
pcm_type.atlfixture { lib "/build/audio-check/libasound_module_pcm_atlfixture.so" }
pcm.!default { type atlfixture }
```

Set `ATL_TEST_PCM` in the test process to a dedicated, writable scratch file
such as `/build/test-home/atl-test.pcm`. Opening each virtual output truncates
this file. The first four bytes hold the test clock in frames, followed by
the PCM16 samples. Run these tests serially.

The ARM run started a stream at 64 frames after writes of 63 and one frame.
Releasing a full 1,024-frame track interrupted a 2,048-frame write and
returned the accepted 1,024 frames. The static tests compared captured
samples across output blocks, repeated loops, a pause inside a loop, seeks,
reloads and float conversion. All 20 audio tests passed three more times.

On the J36, check audible output, pause and resume,
short streams, recovery after an underrun and playback while switching apps.
Listen for gaps when looping and confirm that pausing a loop resumes at the
right sample. The virtual clock cannot measure real output latency.

## ContentResolver sync

The resolver now forwards [changes marked for network sync](https://developer.android.com/reference/android/content/ContentResolver#NOTIFY_SYNC_TO_NETWORK)
to upload-capable adapters in the package. With automatic sync enabled,
edits to the same account and authority share a 30-second delay starting at
the first edit. Observers receive their normal notifications immediately.
The worker checks for removed accounts before delivering uploads.

The manager handles account initialization, cancellation, and
[adapter results](https://developer.android.com/reference/android/content/SyncResult).
It retries temporary failures with increasing delays, respects server
deadlines and can request a full refresh. A failed upload can retry as a
two-way sync. A canceled worker cannot queue a retry when it exits.
Only `ContentResolver.getUserId()` left the detector inventory. The detector
missed gaps in scheduling and completion because those methods already
contained queue code.

The ARM tests used a local provider, simulated accounts, a controlled clock
and real worker threads. They verified version 1 schedule migration,
delivery of a saved edit once after recreating the manager, independent
cancellation of periodic and local requests, permission checks and account
redaction. The primary app process owns the timers. Settings, periodic jobs,
pending edit deadlines and retry timing survive restart. In-flight operations
and one-off retry payloads remain in memory. Cross-process delivery, live
account services and repository updates on the J36 still need device tests.

## AccountManager

The [Android AccountManager API](https://developer.android.com/reference/android/accounts/AccountManager)
and [framework visibility rules](https://android.googlesource.com/platform/frameworks/base/+/master/services/core/java/com/android/server/accounts/AccountManagerService.java)
guide account filtering and chooser grants. The rebuilt DEX removed
`getAccountVisibility`, `setAccountVisibility` and
`removeOnAccountsUpdatedListener` from the detector inventory.

The keyring stores the creator package and visibility overrides in each
account marker. Enumeration reads these markers together. Old empty markers
use the registered authenticator for ownership. Account queries, feature
lookups and listener snapshots use the requesting package. Pre-26 clients
must declare and hold `GET_ACCOUNTS` to qualify for the legacy visible
default. An explicit package override takes precedence over the legacy
defaults. The chooser can grant access to a user-managed hidden account.
It rechecks the grant before returning a name, including when an authenticator
returns directly or a single new account must be inferred.

Account changes reach registered handlers in the same process. Removing
a listener cancels queued deliveries for that registration. The tests cover
type filters, changes across contexts, duplicate registrations, failed writes,
renames, removals, chooser results and cached tokens after revocation.
Run `AccountKeyringTest` only in the isolated ARM test process. Give each run
a new temporary directory and an unused file in `SECRET_FILE_TEST_PATH`.
Set `SECRET_BACKEND=file`, a synthetic `SECRET_FILE_TEST_PASSWORD` and
`DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent`. Keep the test keyring
separate from user data.

ATL uses package identity because apps share a Linux UID. Android signing
relationships, device policy, the credentials permission dialog and
cross-process change notifications remain incomplete. A live authenticator,
the installed J36 keyring and store sign-in still need device verification.

## Connectivity

Registering a [network callback](https://developer.android.com/reference/android/net/ConnectivityManager.NetworkCallback)
now schedules the initial host probe on the connectivity thread. Listeners
share one interface scan per update and receive independent snapshots on
their handlers. The tests use a controlled host to check slow startup,
metering changes, loss, cancellation, timeouts and callback order.

The rebuilt inventory dropped 13 methods in this checkpoint.

| Class | Methods |
| --- | --- |
| [NetworkInfo](https://developer.android.com/reference/android/net/NetworkInfo) | `getExtraInfo`, `getReason`, `getSubtype`, `getSubtypeName`, `isFailover`, `isRoaming`, `setDetailedState` |
| [NetworkCapabilities](https://android.googlesource.com/platform/packages/modules/Connectivity/+/refs/heads/main/framework/src/android/net/NetworkCapabilities.java) | `getEnterpriseIds`, `getOwnerUid`, `getTransportInfo`, `hasEnterpriseId` |
| NetworkRequest.Builder | `setNetworkSpecifier(String)`, `setSubscriptionIds` |

ATL still models a single host connection as Wi-Fi. Legacy clients now
see the same transport as modern clients. Request filtering can handle
subscription and enterprise IDs, but the host does not provide cellular
service. Live F-Droid sync and Aurora session creation still need a J36
with working Internet access.

## Package queries and worker priority

This checkpoint removed 19 signatures from the detector inventory.
Seventeen cover [PackageManager](https://developer.android.com/reference/android/content/pm/PackageManager)
queries for package names, identity, declared permission groups, grants,
component resources, instrumentation, suspension and activity resolution.
ATL uses the package manifest name and host UID. It assigns no additional
Android package groups. Queries for other Android user profiles return no
activities. Explicit intents resolve the named component. Unscoped activity
discovery remains limited to the active package and the existing web handler.

Both [setThreadPriority](https://developer.android.com/reference/android/os/Process)
overloads now use [Linux task priorities](https://man7.org/linux/man-pages/man2/setpriority.2.html).
The ARM test lowered a worker's priority and verified that the calling thread
kept its own priority. Host permissions still limit priority increases.

Diamond stores the Android cache and package installer sessions under the
app's SD data directory. The launcher supplies a private Java temporary
directory per package. Concurrent garbage collection uses at most two
helper threads. Measure input latency and frame timing on the J36 before
making any performance claim.

## App replays

Offline ARM replays on a virtual display used the 5,350-candidate runtime.
F-Droid reached Search and My apps and returned to Discover with Back.
Aurora Store moved between Welcome and Permissions. The window manager
received the request to background the app. These runs sampled 92 and 93
distinct candidates respectively. The earlier offline F-Droid run sampled
103. The inputs and timing differed, so the counts cannot establish that a
specific problem was fixed.

Resume with matched on-device navigation, repository sync, sign-in, playback
and display timing traces. Verify the JNI and Java code together on a rebuilt
card. Cross-process sync, per-UID network accounting, other apps' playback
state and missing services still need integration checks.
The runtime reports its Linux UID and does not isolate each APK under a
separate Android UID. Full platform compatibility remains unverified.

## Implementation order

1. Replay Aurora Store session creation and installation on the rebuilt apps
   image. Check account and network errors, free space on the card, retries
   and Back handling. Record whether the install completes.
2. Exercise the target APKs on Android and ATL with the same inputs. Record
   `ATL_STUB_HITS` to a new file per run and use atl-doctor to compare the
   flows. Prioritize reproducible launch, navigation, rendering, storage and
   playback failures. Check low-frequency calls that determine feature access.
3. Review the rest by service and API contract. Record supported defaults,
   required exceptions, optional hardware and genuine gaps separately. Verify
   permission, unavailable-device and failure behavior before exposing features.
4. Rebuild the shared apps image, compare the new method table and rerun affected
   flows. Add behavioral regression tests. Include APIs missed by the detector,
   especially JNI, missing classes and partially implemented methods.

## Acceptance

For each overload, record the Android behavior, observed ATL behavior, test and
remaining platform dependencies. A changed method body or a run with no hits
does not establish compatibility. For example, `Point.describeContents()`
returns zero and `AdapterView.addView(View)` must throw. Keep instrumentation
enabled for diagnostics, including these defaults. Claim full coverage only
when the relevant contracts and app flows have passed on the target.
