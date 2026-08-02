# Warehouse-monitor architecture

## Runtime boundary

```text
Web/API
  -> WebUiApplication
    -> CameraMonitorManager + warehouse services
      -> camera sources / SQLite
```

`warehouse` never imports `web`. HTTP, HTML and static assets do not contain
camera lifecycle or occupancy rules.

```text
camera/
  base.py             source contract
  source.py           OpenCV one-shot source
  ffmpeg_rtsp.py      FFmpeg RTSP one-shot source
  factory.py          source selection
  health.py           stale/frozen-frame evaluation
  models.py           camera config and snapshots
  manager.py          workers, latest-frame processing and reconnect policy

warehouse/
  models.py           physical slot grid
  slot_observer.py    EMPTY / OCCUPIED / UNKNOWN / FAULT evaluation
  event_store.py      SQLite observation audit trail

web/
  application.py      authenticated application service
  http.py             HTTP and MJPEG adapter
  security.py         session and rate-limit policy
  assets.py           allow-listed package assets
```

`CameraWorker` owns reconnect. Camera sources only open, read once and release;
there is no nested RTSP reconnect loop. `release()` is idempotent. FFmpeg source
termination closes its pipe so worker shutdown can unblock a read.

## Slot state contract

Only explicit `CameraConfig.tag_ids` may influence a warehouse cell. An empty
list is an unassigned camera. `discovery_mode` may expose detections for setup,
but cannot call the warehouse observer or event store.

For a slot's assigned cameras:

```text
visible tag within timeout       -> EMPTY
previously visible, now missing  -> OCCUPIED
no previous valid observation    -> UNKNOWN
no healthy assigned camera       -> FAULT
```

`health.runtime_state` turns an apparently `online` camera into `stale` when
no newly received frame arrives within `camera_stale_after_s`. It can also
report `frozen` when advancing frames repeat their lightweight content
fingerprint beyond `camera_frozen_after_s`. Frozen detection is disabled by
default because a static warehouse scene can be legitimate. Either state leads
to `FAULT` if every relevant camera is unhealthy.

## Diagnostics boundary

`diagnostics/` contains calibration, pose estimation, pose filtering,
single-target tracking, TF and desktop rendering. The CLI diagnostic path may
use them; the production WebUI and warehouse path may not.

## WebUI guardrails

- `webui.py` remains CLI composition only.
- `web/application.py` has no HTTP or HTML markup.
- `web/http.py` owns routes and authorization checks.
- Static pages use external ES modules with one feature owner per module.
- Camera configuration requires the separate camera-admin authorization.
- No logs may include raw RTSP credentials; use `redact_camera_source`.
