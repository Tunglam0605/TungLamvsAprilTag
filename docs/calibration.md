# Camera Calibration Guide

This guide explains how to calibrate your camera for pose estimation.

## Why calibrate?

AprilTag detection only needs a camera image (Phase 1).  To **estimate the
tag's 3D position and orientation** (Phase 3+), the system needs to know
your camera's intrinsic parameters — focal length, principal point, and
lens distortion.

Without a valid calibration:

- Pose estimation is **disabled**.
- The system logs a warning and continues in 2D-only mode.
- No fake or assumed calibration values are ever used.

## Method: OpenCV chessboard calibration

### 1. Print a chessboard

Print the chessboard pattern from:

- [OpenCV calibration pattern](https://raw.githubusercontent.com/opencv/opencv/master/doc/pattern.png)

Measure the **square size** in millimetres.  Count the **internal**
corners (e.g. 9×6 for the standard A4 pattern).

### 2. Run the calibration script

```bash
python -m tunglam_apriltag.calibration.calibrate \
    --rows 9 --cols 6 \
    --square-mm 25.0 \
    --output calibration/my_camera.toml
```

- Hold the chessboard in front of the camera at various angles and
  distances.
- Press **Space** to capture a frame (the script collects 15–20 frames
  for a good calibration).
- Press **q** or **Esc** when done.
- The result is saved to ``calibration/my_camera.toml``.

### 3. Load the profile at runtime

1. Create a local config override (never commit it):

   ```bash
   cp config/default.toml config/local.toml
   ```

2. Set ``[pose]`` section:

   ```toml
   [pose]
   enabled = true
   tag_size_m = 0.100
   calibration_path = "calibration/my_camera.toml"
   ```

3. Run the application:

   ```bash
   python -m tunglam_apriltag --config config/local.toml
   ```

## Profile file format

Each calibration profile is a TOML file like this:

```toml
[profile]
width = 640
height = 480
reprojection_error = 0.35

[profile.camera_matrix]
fx = 615.0
fy = 615.0
cx = 320.0
cy = 240.0

[profile.dist_coeffs]
k1 = -0.28
k2 = 0.07
p1 = 0.001
p2 = -0.002
k3 = 0.0
```

## Resolution matching

The calibration loader automatically selects the profile matching the
current frame resolution.  Keep separate profile files for different
resolutions (e.g. 640×480, 1280×720) in the ``calibration/`` directory.

## Best practices

- Use **at least 15–20 frames** covering the full field of view.
- Avoid blurry images — discard them during capture.
- The reprojection error should be **below 0.5 pixels** for a good
  calibration.
- Re-calibrate if you change the camera focus or resolution.
- Distortion must be handled consistently: either undistort the frame or
  use a pose pipeline that accounts for distortion — never do both.
