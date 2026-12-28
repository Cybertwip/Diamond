# Android app coverage

Use the J36 Ultra ARM build with 5,453 instrumented Java methods as the initial
inventory. Preserve its `stub-hits.tsv` before rebuilding. A method's identity is
its class, name and JVM descriptor. IDs describe one build only.

## Coverage checkpoint

The Java and DEX rebuild lists 5,265 candidates, down 20 from the previous
checkpoint and 188 from the original. 191 signatures left the inventory
and three entered it. Some changes reflect compiler renumbering of
anonymous classes. Intermediate builds listed 5,393, 5,381,
5,376, 5,350, 5,347, 5,346, 5,339, 5,333, 5,330, 5,329, 5,326, 5,313, 5,294
and 5,285 candidates. The detector flags correct framework defaults and
misses some partial implementations. The exact number of missing
behaviors is unknown.

| Detector label | Methods |
| --- | ---: |
| `empty` | 2,196 |
| `empty0` | 2,130 |
| `const` | 583 |
| `throws` | 192 |
| `emptythis` | 110 |
| `returnsarg` | 53 |
| `logs` | 1 |

| Package prefix | Original | Previous | Current | Behavior covered this checkpoint |
| --- | ---: | ---: | ---: | --- |
| `android.media.` | 875 | 856 | 856 | Active playback snapshots and callbacks for AudioTrack and MediaPlayer |
| `android.app.` | 772 | 758 | 757 | Parent navigation, task reconstruction and ActivityGroup state |
| `android.view.` | 580 | 565 | 561 | Nested scrolling, fling propagation and child offsets |
| `android.net.` | 399 | 364 | 361 | Proxy selection, DNS and DHCP changes, subscription filtering |
| `android.content.` | 272 | 242 | 241 | Provider queries, typed files, cancellation and client release |
| `android.telephony.` | 262 | 262 | 261 | Subscription and location checks on modem registration data |
| `android.os.` | 222 | 191 | 181 | Volume state, callbacks, allocation and file permissions |

These rows cover selected packages. For example, the old playback query
constructed an empty list, so the detector already excluded it. The new
tests check that simultaneous players produce independent snapshots and
that handlers receive playback changes in order. Playback tracking stays
within the process. Telephony tests simulate modem and SIM properties.
Embedded child windows and cross-process task management
remain incomplete.

The ARM suite passed all 205 tests across 31 classes with normal permissions
and again with `MANAGE_EXTERNAL_STORAGE` denied. The display uses the active
GDK monitor's refresh rate and falls back to 60 Hz when timing is unavailable.
The presentation deadline is estimated at one refresh interval.

## Native game startup and drawing

The J36 crash trace for Angry Birds Classic pointed to the call into a
native library's constructor array. The ARM loader had replaced in-place
relative addends with the library base. An ARM test library with ordered
constructors, a Thumb function pointer, a data pointer and a destructor
reproduced the crash with ordinary REL and Android packed relocations.
Both formats and RELR passed with the updated loader. Verify the original
game on the J36 after installing the rebuilt Android runtime.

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

Seven signatures left the inventory at this checkpoint. Three implement
pause state, two expose navigation request flags, and two now inherit
scrollbar styling and child removal from the Android view classes.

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
state, missing services and the remaining methods still need contract checks.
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
