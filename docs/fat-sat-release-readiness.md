# FAT/SAT and release-candidate readiness

`python -m tunglam_apriltag.qualification release-candidate --output release-candidate.json`
exports a local, machine-readable release-candidate manifest. It does not deploy,
restart, connect to cameras, or alter the monitoring runtime.

The command includes the current dataset audit and safety metrics, Phase 6 deterministic
fault evidence, optional Phase 7 shadow evidence, Phase 8 accelerated stress evidence,
optional real-time 24/48/72-hour soak analyses, a source fingerprint, and git branch/HEAD
and dirty flag. The fingerprint contains only relative paths and SHA-256 values; exported
manifests do not include credentials, captured configuration content, source URLs, image
paths, or raw evidence payloads.

Optional reports are supplied with `--fault-report`, `--shadow-report`, `--stress-report`,
and `--soak-24h-report` / `--soak-48h-report` / `--soak-72h-report`. Without local Phase 6
or Phase 8 report files the command runs their deterministic local harnesses. Those runs
remain engineering evidence, not site validation.

Unless overridden, `--dataset-dir` reads `data/qualification/live`; a missing or malformed
directory is reported as unavailable evidence, never as successful coverage.

## Release semantics

`ENGINEERING_RC_READY` means the available local fault/stress evidence has passed and no
unsafe false-empty evidence is present. A dirty worktree is recorded for traceability but
does not by itself invalidate those test results.

`SITE_VALIDATION_BLOCKED` means final release is not eligible. This is the expected status
when required physical FAT/SAT or real-time soak evidence is missing. In particular, a
synthetic dataset, deterministic fault suite, accelerated stress result, or shadow result
can never satisfy a physical gate.

`RELEASE_ELIGIBLE` is emitted only when local safety evidence passes, no unsafe false-empty
evidence exists, and every mandatory physical gate has an explicit site attestation. It is
not a deployment action or authorization to deploy.

An unsafe false-empty in dataset safety metrics, fault evidence, accelerated stress, or a
soak report blocks release immediately.

## Mandatory physical FAT/SAT matrix

| Gate ID | FAT/SAT evidence required |
| --- | --- |
| `nominal_empty` | Physical nominal EMPTY operation |
| `nominal_occupied` | Physical nominal OCCUPIED operation |
| `occlusion` | Physical occlusion behavior |
| `wrong_tag` | Physical wrong-tag rejection |
| `lighting_glare_blur` | Physical lighting, glare, and blur behavior |
| `geometry_drift` | Physical geometry-drift safe response |
| `disconnect_reconnect` | Physical camera disconnect/reconnect response |
| `stale_frozen_frame` | Physical stale/frozen-frame safe response |
| `multi_camera_isolation` | Physical multi-camera isolation |
| `wcs_mqtt_no_unsafe_publication` | WCS/MQTT observation with no unsafe publication |
| `rollback` | Rollback procedure exercised at site |
| `operator_rbac_controls` | Operator/RBAC controls tested at site |
| `soak_24h` | Valid 24-hour real-time soak evidence |
| `soak_48h` | Valid 48-hour real-time soak evidence |
| `soak_72h` | Valid 72-hour real-time soak evidence |

Physical attestation is intentionally explicit. Supply one or more JSON files using
`--physical-evidence`; each must set `"evidence_origin": "physical_site"`, `"passed": true`,
and a `checks` object whose gate IDs are `true` (or `{ "passed": true }`). For example:

```json
{
  "evidence_origin": "physical_site",
  "passed": true,
  "checks": { "nominal_empty": true, "nominal_occupied": true }
}
```

The manifest records missing gates as blockers. It never infers an attestation from sample
labels, local tests, or an omitted evidence report.
