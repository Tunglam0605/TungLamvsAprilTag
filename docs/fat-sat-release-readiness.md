# FAT/SAT and release-candidate readiness

`python -m tunglam_apriltag.qualification release-candidate --output release-candidate.json`
exports an evidence-only local manifest. It does not deploy, restart services, or
connect to cameras. Local fault, stress, dataset, shadow, and soak reports are
engineering evidence only: they cannot satisfy a physical FAT/SAT gate.

## Release semantics

Successful local and fully bound physical evidence produces
`SITE_VALIDATION_REVIEW_REQUIRED`, never automatic `RELEASE_ELIGIBLE`. This
repository has no trusted identity or signature verifier: `signature_verified`
inside a self-declared JSON is not trusted. Final trusted approval is therefore
external/manual until a verified approval mechanism exists. Incomplete or failed
evidence is `SITE_VALIDATION_BLOCKED`. A dirty tree is recorded, and its changed
tracked bytes change the source fingerprint.

The source fingerprint hashes every Git-tracked file by relative path and
SHA-256 content hash. That includes native sources, scripts, web assets,
packaging/systemd material, build metadata, and lock files. Ignored or absent
deployment binaries are not inferred or hashed.

Supply deployment evidence with `--deployment-report DEPLOYMENT.json` and physical
artifacts with `--evidence-root EVIDENCE_DIRECTORY`; the CLI passes both to the
same `build_release_manifest()` semantics as the Python API. Deployment evidence
must use schema version 1 and kind `deployment_runtime_evidence`, bind non-empty
company/site/warehouse IDs, revision, source fingerprint, target platform, Python
version, implementation (`CPython`), architecture (`x86_64`), device IDs, and
warehouse camera scope. Every artifact declares an evidence `path`, an absolute
production `runtime_path`, and SHA-256.
Exactly one artifact for each role is required: `source_archive_or_tree`,
`native_extension`, `runtime_config`, `systemd_unit`, `python_executable`, and
`requirements_lock`.

Roles are validated and cross-bound. The native extension must be a structurally
valid little-endian ELF64 `ET_DYN` for x86_64, with bounded header tables and a
CPython ABI filename matching the declared Python major/minor. The Python executable
must be an executable x86_64 ELF `ET_EXEC`/`ET_DYN`; text and shebang scripts fail.

The source role uses `deployed_source_manifest` schema version 2. Its complete,
non-empty, unique relative file list is resolved below `deployed_source_root`;
release opens and hashes every deployed file and reconstructs the fingerprint with
the same algorithm as `source_fingerprint()`. Self-declared digests, missing entries,
duplicates, traversal, and altered bytes fail. Opaque archives remain rejected.

The deployed `requirements-production.lock` must equal the audited tracked lock
bytes. Runtime TOML is parsed and its monitored slot-camera scope (or configured
cameras when no slot mapping exists) must equal deployment `camera_ids`. Systemd
`ExecStart` must use the declared Python runtime path, exact
`-m tunglam_apriltag.webui`, and the runtime config's `--config` path. Runtime paths
and all Python/platform/source/site bindings participate in the deployment digest.
Runtime-config contents and credentials are never exported.

This establishes identity and internal consistency of the supplied artifacts. It
does not establish a hermetic or byte-for-byte reproducible build. Python wheel
hashes, compiler/toolchain versions, FFmpeg/system packages, OS package repositories,
and other build inputs remain separate controls until explicitly pinned.

## Official raw-soak evidence contract

A caller-supplied analysis summary is not authoritative. Each 24/48/72-hour CLI
input must instead be an evidence envelope:

```json
{
  "schema_version": 1,
  "kind": "official_soak_evidence",
  "target_hours": 72,
  "checkpoint_artifact": {
    "path": "soak/soak-72h.jsonl",
    "sha256": "<sha256-of-raw-checkpoint-file>"
  }
}
```

The path is resolved beneath `--evidence-root`; traversal, symlink escape, missing
files, and hash mismatches are blocked. Release reads the raw JSON/JSONL checkpoints
and reruns `analyze_soak_checkpoints()` with the immutable official policy. An
optional `summary` is accepted only when it exactly equals the recomputed report.
A full-shape caller-created report without raw evidence is rejected.

The recomputed report must have schema version 1, kind `real_time_soak_analysis`,
analyzer version 1, policy ID `warehouse_official_soak_v1`, policy version 1, the
exact target duration, sufficient observed duration, strictly increasing unique
timestamps and elapsed values, finite numeric summaries, and the complete required
camera scope. With deployment evidence, every checkpoint camera scope must equal
the deployment camera IDs.

All ten official gates must exist and be the literal boolean `true`:

- `evidence_valid`, `duration`, `checkpoint_continuity`, and
  `monitoring_coverage`;
- `no_restarts_crash_or_oom`, `no_unsafe_transitions`, and `memory_bounded`;
- `recorder_within_policy`, `required_camera_health_coverage`, and
  `reconnects_within_policy`.

Missing gates, truthy strings/numbers, duplicate checkpoint inflation, NaN/Inf,
custom diagnostic policies, counter regressions, or recorder retention failures
are rejected. All 24/48/72-hour reports must pass before their corresponding
physical soak gates can be covered; an attestation alone cannot satisfy a soak.

The soak `unsafe_empty_transitions` counter is a software runtime invariant only.
It is distinct from physical False-EMPTY, which requires operator-labelled OCCUPIED
FAT/SAT evidence and is evaluated by the physical release gates.

## Mandatory physical FAT/SAT matrix

| Gate ID | FAT/SAT evidence required |
| --- | --- |
| `nominal_empty` / `nominal_occupied` | Physical nominal operation |
| `occlusion`, `wrong_tag`, `lighting_glare_blur`, `geometry_drift` | Physical adverse-condition response |
| `disconnect_reconnect`, `stale_frozen_frame`, `multi_camera_isolation` | Physical camera fault/isolation response |
| `wcs_mqtt_no_unsafe_publication` | WCS/MQTT no-unsafe-publication observation |
| `rollback`, `operator_rbac_controls` | Site rollback and access-control exercise |
| `soak_24h`, `soak_48h`, `soak_72h` | Valid real-time site soak evidence |

## Physical attestation contract

A generic `{ "checks": { "...": true } }` JSON never satisfies a gate. Each
physical report must use `schema_version: 1`, `evidence_origin:
"physical_site"`, and the literal boolean `passed: true`, with all of:

- `company_id`, `site_id`, `warehouse_id`, non-empty `device_ids` and
  `camera_ids`, `start_timestamp`, `end_timestamp`, `operator_id`, and
  `approver_id`.
- The exact `tested_git_commit`, `source_fingerprint_digest`, and
  `deployment_fingerprint_digest` being evaluated.
- `evidence_artifacts`: at least one unique typed record containing `id`, `type`,
  `path`, `sha256`, `start_timestamp`, and `end_timestamp`. Paths are
  resolved beneath the supplied evidence root; traversal, missing files, and byte
  hash mismatches are rejected. The JSON artifact must match its declared
  gate-specific type and site/device/camera binding. Gate IDs may reference only
  these verified IDs, with an explicit object result for every covered gate: `{ "passed": true,
  "evidence_artifact_ids": ["..."] }`.
- `attestation_integrity` exactly declaring
  `HASHES_DECLARED_NOT_CRYPTOGRAPHICALLY_VERIFIED` and
  `signature_verified: false`.

Physical company/site/warehouse, revision/fingerprint, and device/camera sets must
exactly match the authoritative deployment report. Artifact hashes validate bytes
and bindings but do not authenticate people or provide cryptographic authenticity.
Missing or mismatched bindings, identities, timestamps, gate results, or artifacts
leave the gate missing and block release.

Every `operator_labelled_site_observation` is one independently validated scenario
record with exactly one `scenario`/`gate_id`, `slot_id`, `camera_id`, and
`operator_ground_truth`. Nominal records require the matching EMPTY/OCCUPIED truth.
Wrong-tag evidence requires unequal expected/detected tag IDs. Lighting, geometry,
reconnect, stale/frozen, and multi-camera gates require their respective condition,
geometry, before/after, freshness, or per-camera health fields. One generic record
declaring nine `gate_ids` supports none of those gates.
