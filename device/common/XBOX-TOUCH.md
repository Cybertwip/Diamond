# Xbox Cloud Gaming on Diamond touch displays

The shared touch dashboard sizes the Xbox library, sign-in and device-code
windows to the space below the status bar. Swipe down from the left half
of the status bar to toggle the keyboard or from the right half to toggle
the gamepad. Swipe up from the bottom edge for the app preview.

The virtual pad appears automatically after live game video is decoded. Its docks arrange the
left D-pad, right ABXY cluster, triggers, thumbsticks, and system controls around the center of
the stream. The colored outline and depressed state show which actions registered.
You can also show the pad manually with an older Xbox runtime.
Typed input and overlay/physical controller transitions neutralize held touch
controls. The dashboard edge gestures still belong to Diamond.

## Verify before shipping

1. On Pixi 7 with no controller, boot to Xbox. Tap library and sign-in targets, including near the
   bottom of the screen; controls must not cover the library. Open a stream and verify that
   controls appear only when video is playing. Dismiss a service error and verify a clean library.
2. While playing, use stick + face button simultaneously. Swipe a finger from the video onto a
   control and check for stray presses. Open the keyboard, swipe up from the bottom
   edge and tap the preview to return to the stream.
3. Attach/detach an Xbox-compatible controller while playing; the on-screen pad should hide/show
   where appropriate, with no stuck buttons. Verify each shoulder, trigger, D-pad direction,
   stick click and system target at the available orientation.
4. Verify the physical-controller flow on J36 Ultra with the same OpenXCloud app payload.
5. Hardware-independent geometry preview:
   `cargo run --manifest-path device/j36-ultra/rust/Cargo.toml --features alcatel-9006w --bin dashboard -- --render-preview /tmp/xbox-touch.ppm --preview-page xbox --width 1024 --height 600`.
   This previews dashboard geometry, not a cloud connection.
