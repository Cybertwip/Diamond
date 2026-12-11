# Diamond Camera
Use the Camera dashboard tile to open Camera Studio. The cameras are off when
the app opens.

- Choose **Device / USB** to list Linux V4L2 capture nodes. Media-controller,
  metadata and codec-only nodes are not cameras. Plug in a UVC camera and tap
  **Refresh devices** if it does not appear automatically. An isolated app
  session may only have the camera nodes present at launch; reopen Camera
  after connecting a device if refreshing doesn't see it.
- Choose **IP camera** for an explicit RTSP or direct HTTP(S) video stream. This
  is not an IP scanner or web browser. Enter an unauthenticated camera URL;
  URLs with embedded credentials and playlist-based sources are unsupported.
- Select **Feed 1** or **Feed 2**, choose a source, then **Start preview** or
  **Connect**. Both feeds can run at once. Press **Stop feed** to stop only the
  current tile; **Exit** closes both. With a controller, use the D-pad, A and
  B. The screen keyboard also works with the D-pad and A.
- **Capture photo** saves one PNG from the current feed's preview to the
  removable app SD card's **Camera** directory. The app cannot save without
  the verified writable SD mount, and never falls back to internal storage.
  Capture uses the preview resolution and may include letterboxing. If the
  card is removed during capture, the app reports a save error rather than
  writing to temporary or internal storage.

The app decodes at most two video-only streams. Each tile is bounded to a
480×288 preview at 10 frames per second, and discards old frames rather than
building an unbounded queue. Existing board cameras work only if the kernel
exposes a working V4L2 capture device. A build that lacks a board's camera
driver does not gain a device node by shipping this app.

Each decoder is tied to the Camera process on Linux. Closing Camera or the
dashboard stops the feeds; if the supervisor must force-quit Camera, Linux
also kills its decoders. This applies to USB and network preview alike.
