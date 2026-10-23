# Hardware validation checklist

Ubuntu Server x86-64 is the primary production target. Run these checks on the
actual Linux server with production-like camera resolution and network
topology. Windows remains a supported development/portable environment, but a
Windows result is not a substitute for Linux production validation. This
checklist does not claim that a soak test has passed.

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
- Verify `monitoring.toml.last-known-good`, five rotating backups and permission
  mode `600`; corrupt a copied test config, never the live production file.
- With at least one active browser, measure multipart MJPEG frame-arrival FPS,
  p50/p95/max inter-frame gaps, JPEG latency and network throughput for every
  preview profile. High quality should approach its 15 FPS low-latency cap; preview testing must
  not reduce capture or processing FPS.
- Repeat network measurements separately for LAN and VPN/WireGuard cameras.
  Record latency jitter even when packet loss is zero.
- Close every WebUI camera and verify `preview_clients == 0` and JPEG encoding
  becomes idle while capture, detection, FSM and MQTT continue normally.

## Ubuntu service operation

Use `systemd` with an unprivileged service account, an absolute working
directory and explicit writable paths for configuration, data and logs. Keep
WebUI/admin tokens in a root-owned environment file rather than in the unit,
repository or command history. Validate graceful stop, automatic startup after
reboot and exactly one WebUI process bound to the configured port.

Before and after deployment, hash `config/monitoring.toml` and verify camera,
ROI, warehouse and MQTT settings were not replaced by source synchronization.
On Linux, record `decode_backend`, FFmpeg version, VAAPI/device availability,
CPU, RAM, worker-thread count and FFmpeg process count.

On a dedicated appliance, install `packaging/systemd/journald-appliance.conf`
as a journald drop-in and confirm `journalctl --disk-usage` remains within the
512 MB/14-day policy. The drop-in limits the host-wide journal, so coordinate a
different policy when the Ubuntu machine runs unrelated services.

## Windows development/portable operation

Use Task Scheduler or NSSM to start `tunglam-apriltag-webui` with explicit
`config/` and `logs/` paths. Use a service account with write access only to
the configuration and log locations that deployment actually needs; keep the
monitoring TOML and its backups out of source control.
