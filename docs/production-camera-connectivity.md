# Production camera connectivity patch

This report describes the coordinated Manager, Frontend, Backend, and Tiandy
Camera patch. It depends on the existing Compose gateway, the local Nginx
frontend, and the native length-delimited MJPEG contract.

## Findings and corrections

- The previous deployment published only IPv4 and redirected the app to
  `localhost`. Manager now publishes the app and API on `127.0.0.1` and
  `::1` when the host has IPv6 loopback. Manager opens the app on the IPv4
  loopback address. The connected frontend uses its page origin for API and
  camera requests. A standalone frontend with no API configuration still
  starts in preview mode. [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)
- The reported valid CH6 JPEGs established delivery through the HTTP stack.
  The preview now reads the multipart response, decodes each complete JPEG,
  and draws it to a canvas. It marks a preview live after the first drawn
  frame. EOF, failed decoding, HTTP errors, and lack of frames trigger bounded
  retries. Changing channels, hiding the page, and closing the picker stop the
  current stream. [Fetch cancellation](https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API/Using_Fetch)
- Gateway response forwarding stripped hop-by-hop headers but kept upstream
  `Date` and `Server`, so multiple layers could emit them. Gateway now strips
  those two upstream headers while preserving multipart metadata and native
  response payloads. Browser-facing Nginx emits one of each.
- Preview connections previously shared the Gateway's upstream pool with
  control and capture requests, had no Gateway read deadline, and depended on
  body-generator cleanup. Each preview now uses the bounded preview pool and a
  read deadline. Backend and Gateway close their upstream connections even when
  the downstream disconnects before the first frame. The admission gate still
  closes previews and tracks admitted writes through their final response.
  The Gateway never replays writes.
- Camera reports RTSP open failures, interrupted reads and stale frames per
  channel. Reconnect waits back off and stagger across channels. The patch
  keeps the selected RTSP stream and the fresh-frame requirements for capture.
  Physical validity on CH1, CH3 and CH9 still depends on NVR playback.

## Investigating an interruption on the station

Use the Manager service list and compare requests through the app origin and
the gateway API port. A maintenance 503 indicates a closed admission gate.
A 502 means the gateway could not obtain an upstream response. A 504 indicates
an upstream timeout. Camera routes can also return a hardware-specific 503.
Use the response error code and request ID, when present, to identify the layer.

From the Manager Compose project, inspect recent `frontend`, `gateway`,
`backend` and `cameras` logs over the same time window. Backend request logs
include an ID, duration and interrupted-response outcome. Gateway logs upstream
transport failures. If regular reads remain available but a camera goes
offline, compare that channel's playback and configured substream in the NVR.
Check channel enablement, permissions, substream encoding and stability before
changing the station configuration.

The local test machine had both loopback families available but no running
production Cabek Compose project. The historical NVR address resolved to a
Wi-Fi route here. The reported production interruptions and the cause of the
three physical RTSP timeouts could not be reproduced on this machine.

## Verification

The Frontend suite passed 838 tests and the connected build succeeded. Manager
passed 162 tests, with 12 opt-in integration scenarios skipped in the default
suite. The Backend camera, capture, demo, and diagnostics regression selection
passed 35 tests. The Camera retry and stale-frame tests passed.

The two opt-in connectivity tests passed separately. Their isolated stack
decoded CH6 through the real Nginx recipe, Gateway, Backend camera router and
Camera service over IPv4 and IPv6. It checked stream cleanup, API reads during
preview, maintenance admission, and one `Date` and `Server` header. Docker
published only the two expected loopback bindings. Both fixtures used synthetic
data. Physical cameras and Firefox display on the Ubuntu station remain manual
acceptance checks.

Run `tests/integration/test_camera_connectivity.py` with
`CABEK_CONNECTIVITY_SOURCES` pointing to the sibling `frontend`, `backend` and
`camera` release source directories. Build Frontend in connected mode first.
Use a Python environment with the application test dependencies and the
`nginx:1.27-alpine` image in Docker.

## Coordinated patch release

| Component | Local tag |
| --- | --- |
| Cabek AI Manager | `v0.3.5` |
| Cabek Frontend | `v0.3.1` |
| Cabek AI Backend | `v0.3.1` |
| Tiandy Camera API | `v0.1.2` |

Publish all component tags as stable releases before making the Manager patch
available. The Manager Docker recipe verifies that the Frontend source supports
connected same-origin mode before rebuilding. Manager v0.3.5 includes both the
ESP32 deployment repair and the production connectivity patch.

## Manual station acceptance

- [ ] Verify the app and its `/api/cameras` route on both `127.0.0.1` and
      `[::1]`. Verify LAN addresses cannot open the app or API.
- [ ] Open CH6 in Firefox and check that its preview is visibly live before the
      status changes to **En direct**. Switch channels and close the picker
      several times. Confirm that only the current camera preview is connected.
- [ ] Interrupt and restore the CH6 stream. Confirm the preview reconnects and
      ordinary API reads remain available. Compare timestamps and request IDs
      if the broader API still drops.
- [ ] Check CH1, CH3 and CH9 individually in the NVR, with the exact substream
      configured on the station. Compare the Camera open, read and freshness
      diagnostics with the NVR playback result.
- [ ] Start with a real active dossier. Verify previewing does not change its
      selected capture channels, stale frames cannot satisfy capture, and the
      maintenance gate waits for admitted capture work before replacement.
- [ ] Open standalone preview mode and verify it still runs without a backend.
