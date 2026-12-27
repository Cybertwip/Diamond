# Android app coverage

Use the J36 Ultra ARM build with 5,453 instrumented Java methods as the initial
inventory. Preserve its `stub-hits.tsv` before rebuilding. A method's identity is
its class, name and JVM descriptor. IDs describe one build only.

## Coverage checkpoint

The Java and DEX rebuild lists 5,347 candidates, down 106 from the original.
109 signatures left the inventory and three entered it, including compiler
renumbering of anonymous classes. Intermediate builds listed 5,393, 5,381,
5,376 and 5,350 candidates. These counts measure the detector's output.
Correct framework defaults can still trigger it, and it misses some gaps.

All 47 behavior tests passed on the ARM runtime under emulation with the J36
heap settings. These cover display timing, mode snapshots, filtered listener
events, process and memory reporting, ART debugging, system properties,
pointer history, multitouch, joystick axes, preferences, scheduling,
instrumentation, traffic accounting and media. The display uses the active
GDK monitor's refresh rate and falls back to 60 Hz when timing is unavailable.
The presentation deadline is estimated at one refresh interval.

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

1. Reproduce and address concrete gaps in activity results, WebView navigation
   state, streaming media and ContentResolver sync. Check lifecycle, errors,
   cancellation and cleanup alongside successful calls.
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
