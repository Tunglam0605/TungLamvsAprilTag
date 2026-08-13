# Hardware validation checklist

Run these checks on the central PC with production-like camera resolution and
network topology. This checklist does not claim that a soak test has passed.

- Start with 4, then 8 and (if required) 16 RTSP cameras; record CPU, RAM,
  worker-thread count and FFmpeg process count.
- Reboot a camera, restart its RTSP stream and disconnect/reconnect its switch
  port. Confirm the affected slots become `FAULT`, then recover only after
  fresh visible evidence.
- Test bad credentials, a missing FFmpeg executable and a PC reboot. Confirm
  credentials/tokens never appear in logs.
- Enable frozen detection only after collecting static-scene samples for that
  camera; tune its threshold before relying on it operationally.
- Verify configuration backup/restore before commissioning.

## Windows service operation

Use Task Scheduler or NSSM to start `tunglam-apriltag-webui` with explicit
`config/` and `logs/` paths. Use a service account with write access only to
the configuration and log locations that deployment actually needs; keep the
monitoring TOML and its backups out of source control.
