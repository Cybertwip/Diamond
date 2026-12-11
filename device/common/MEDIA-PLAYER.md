# Diamond media player

Diamond Music uses one interface on J36 Ultra and Pixi 7. MP3 opens with
track and artist metadata (or the filename), a spectrum of the audible
signal, elapsed/total time, and a seek rail with drag preview. The transport
offers back ten seconds, play/pause/replay, forward ten seconds, and close.
The timeline is disabled when the decoder cannot report a duration. A
completed track stays open so it can replay or close without relaunching.

On Pixi 7, video plays in the existing private supervised display. The
reworked on-screen controls fade while playing; tap the picture to reveal
them, then use the seek rail or transport. Controls stay visible while
paused. The selected file remains mounted read-only in the app runtime.
Unsupported formats and still images keep the FFplay path. On J36, use
the D-pad to choose a control, then A to activate it, or B to return. Its
existing video scanout and decode paths stay in use.

## Verification

Run `python3 device/j36-ultra/tests/test_media_controls.py` for shared
transport bounds, button hits, draw clipping, and seek clamping. The native
players can also run locally from a Linux development build, with an MP3
or video path followed by the window width and height. Supplying an
additional display name to the video player selects Pixi's native touch
overlay. Test audio, touch release/drag, buffering, and app return on
both physical devices before a firmware release.
