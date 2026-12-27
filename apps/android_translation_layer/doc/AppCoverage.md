# Android app coverage

Use the J36 Ultra ARM build with 5,453 instrumented Java methods as the initial
inventory. Preserve its `stub-hits.tsv` before rebuilding. A method's identity is
its class, name and JVM descriptor. IDs describe one build only.

## Paused checkpoint

The rebuilt Java inventory has 5,393 candidates. Sixty signatures left the
inventory after accounting for three renumbered anonymous class methods.
Work so far covers parts of activity results and cancellation, WebView history,
media, sync scheduling, instrumentation, touch handling and traffic accounting.
Eleven ARM behavioral tests passed. One offline ARM F-Droid run on the original
runtime reached 103 distinct candidates. These figures do not establish parity.

Resume with matched on-device navigation, playback and sync traces. Verify the
new JNI and Java code together on a rebuilt card. Cross-process sync, per-UID
network accounting, other apps' playback state, missing services and the rest
of the method inventory still need contract checks. Keep the per-signature
comparison and observed hit counts separate from the behavior test results.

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
