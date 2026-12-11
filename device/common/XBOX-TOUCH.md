# Xbox Cloud Gaming on Diamond touch displays

The Pixi dashboard identifies a live touchscreen through its evdev decoder. Xbox displays a
normal touchable library, sign-in, and device-code window, sized to the supervisor's measured
viewport rather than a fixed desktop window. The Xbox title has **Controls**, **Keyboard** and
**Pause** when the touchscreen is connected. A physical controller keeps its normal behavior.

The virtual pad appears automatically after live game video is decoded. Its docks arrange the
left D-pad, right ABXY cluster, triggers, thumbsticks, and system controls around the center of
the stream. The colored outline and depressed state show which actions registered.
Use **Hide Pad** for more viewing room, or **Controls** to show it manually even with an older
Xbox runtime. Typed input and overlay/physical controller transitions neutralize held touch
controls. The dashboard edge gestures still belong to Diamond.

## Verify before shipping

1. On Pixi 7 with no controller, boot to Xbox. Tap library and sign-in targets, including near the
   bottom of the screen; controls must not cover the library. Open a stream and verify that
   controls appear only when video is playing. Dismiss a service error and verify a clean library.
2. While playing, use stick + face button simultaneously. Swipe a finger from the video onto a
   control; this should not manufacture a press. Open the keyboard and pause menus, then resume.
3. Attach/detach an Xbox-compatible controller while playing; the on-screen pad should hide/show
   where appropriate, with no stuck buttons. Verify each shoulder, trigger, D-pad direction,
   stick click and system target at the available orientation.
4. Verify the physical-controller flow on J36 Ultra with the same OpenXCloud app payload.
5. Hardware-independent geometry preview:
   `cargo run --manifest-path device/j36-ultra/rust/Cargo.toml --features alcatel-9006w --bin dashboard -- --render-preview /tmp/xbox-touch.ppm --preview-page xbox --width 1024 --height 600`.
   This previews dashboard geometry, not a cloud connection.
