# Android app coverage

Use the J36 Ultra ARM build with 5,453 instrumented Java methods as the initial
inventory. Preserve its `stub-hits.tsv` before rebuilding. A method's identity is
its class, name and JVM descriptor. IDs describe one build only.

## Coverage checkpoint

The Java and DEX rebuild lists 5,329 candidates, down 124 from the original.
127 signatures left the inventory and three entered it, including compiler
renumbering of anonymous classes. Intermediate builds listed 5,393, 5,381,
5,376, 5,350, 5,347, 5,346, 5,339, 5,333 and 5,330 candidates. The detector flags
correct framework defaults and misses some partial implementations. The
exact number of missing behaviors is unknown.

| Detector label | Methods |
| --- | ---: |
| `empty` | 2,205 |
| `empty0` | 2,173 |
| `const` | 594 |
| `throws` | 192 |
| `emptythis` | 111 |
| `returnsarg` | 53 |
| `logs` | 1 |

All 116 behavior tests passed with the rebuilt DEX on the emulated ARM
runtime. The suite includes 13 new sync tests, 20 AudioTrack tests, six
WebView tests, 16 activity result and installer tests and 14 notification
and photo picker tests. The original 47 cover display timing, mode snapshots,
filtered listener events, process and memory reporting, ART debugging, system properties,
pointer history, multitouch, joystick axes, preferences, scheduling,
instrumentation, traffic accounting and media. The display uses the active
GDK monitor's refresh rate and falls back to 60 Hz when timing is unavailable.
The presentation deadline is estimated at one refresh interval.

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

1. Check account changes and listener delivery during add, remove and rename
   operations. Verify account visibility, permissions and cancellation before
   retesting background updates with installed apps.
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
