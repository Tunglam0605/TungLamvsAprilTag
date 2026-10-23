# PC experiment — 0.9.2rc1

This build is for controlled four-camera validation before promotion to `main`.
It keeps the camera source at native/high resolution, caps automatic RTSP input
at 10 FPS, preserves the 0.9.1 timing-jitter FSM fix, and fuses only nearby
AprilTag detector ROIs. ROI fusion never rescales source pixels.

## Safety boundary

Do not replace the existing working tree or local `monitoring.toml`. Create a
separate Git worktree so uncommitted production changes and warehouse history
remain untouched.

### Windows PowerShell

```powershell
cd "C:\Users\Admin\Documents\STM32\TungLamvsAprilTag"
git fetch origin
git worktree add "..\TungLamvsAprilTag-exp-092rc1" origin/experiment/pc-multicamera-v0.9.2
cd "..\TungLamvsAprilTag-exp-092rc1"
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item "..\TungLamvsAprilTag\config\monitoring.toml" ".\config\monitoring.toml"
& .\.venv\Scripts\python.exe -m pytest -q
```

Start the experimental WebUI:

```powershell
$env:APRILTAG_WEBUI_TOKEN = "<webui-token>"
$env:APRILTAG_CAMERA_ADMIN_TOKEN = "<camera-admin-token>"
& .\.venv\Scripts\python.exe -m tunglam_apriltag.webui `
  --config .\config\monitoring.toml `
  --bind 0.0.0.0 `
  --port 8080 `
  --log-level INFO
```

Do not run the stable and experimental processes on port 8080 at the same time.
If side-by-side comparison is required, stop the stable service first or use a
separate copied configuration/data directory and another port.

## Test sequence

1. Record a 0.9.1 baseline with the same four cameras, same RTSP streams, same
   ROI assignments and no configuration changes.
2. Run 0.9.2rc1 with one camera for 5 minutes.
3. Run two cameras for 10 minutes.
4. Run all four cameras for at least 30 minutes.
5. Keep the warehouse scene static for at least 10 minutes and verify that
   stable slot states do not flap.
6. Cover/uncover representative tags and verify the normal 2 s occupancy
   debounce and recovery behaviour.
7. Disconnect one camera briefly, reconnect it, then perform a sustained outage
   test to confirm transient jitter does not flash FAULT while a real loss still
   becomes FAULT after the supervisor decides the camera is unhealthy.
8. Open preview for one camera and then all required previews; verify preview
   load does not destabilize recognition.

## Metrics to capture

Sign in as camera administrator and inspect `/api/v1/metrics` plus the camera
debug view. Record at minimum:

- `capture_fps`
- `processing_fps`
- `detector_latency_ms`
- `pipeline_latency_ms`
- `skipped_frames`
- `decode_backend`
- `detector_backend`
- `effective_detector_width` / `effective_detector_height`
- `effective_quad_decimate`
- `minimum_observed_tag_edge_px`
- `minimum_work_tag_edge_px`
- `tag_edge_guard_satisfied`
- `recognition_transport_mib_s`

Also record CPU, RAM and GPU/video-decode utilization from the operating system.

## Acceptance criteria

The build is suitable for the next pilot stage only when all of these are true:

- Native/high-resolution source quality is retained; no fixed 720p/960p downscale
  is introduced by the experiment.
- `minimum_observed_tag_edge_px` stays at or above the configured working guard
  for the farthest valid tag, or the adaptive controller backs off decimation.
- Four-camera `processing_fps` is at least 5 FPS per active camera under the
  real warehouse configuration.
- Normal four-camera `pipeline_latency_ms` stays below 500 ms, with a target of
  200–300 ms after warm-up.
- No repeated `EMPTY -> FAULT -> UNKNOWN -> EMPTY` cycle occurs from timing
  jitter or one stale observation.
- A real sustained loss of all usable views still reaches `FAULT`.
- A static warehouse does not generate repeated semantic MQTT state changes;
  only configured heartbeat traffic should remain.
- No worker restart loop, unbounded frame age or continuously increasing backlog
  is observed.

If recognition quality and latency conflict, recognition quality wins. Do not
increase `quad_decimate` beyond the tag-edge guard merely to meet an FPS target.

## Rollback

Stop the experimental process. The stable working tree is unchanged because the
experiment uses a separate worktree. Return to the stable service/build and,
when no longer needed, remove the experiment with:

```powershell
cd "C:\Users\Admin\Documents\STM32\TungLamvsAprilTag"
git worktree remove "..\TungLamvsAprilTag-exp-092rc1"
```

Do not delete the experimental worktree while its WebUI process is still running.
