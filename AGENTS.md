# AGENTS.md

## Authoritative instructions

Before changing any file, read [`README.md`](README.md) in full.

`README.md` is the authoritative **Project Contract** for this repository. If implementation, tests, comments, assumptions, or agent defaults conflict with the README, the README wins unless the repository owner explicitly approves a contract change.

## Mandatory workflow

1. Identify the current implementation phase defined in README.
2. State assumptions, constraints, data flow, and affected modules before coding.
3. Implement only one primary phase per pull request.
4. Preserve module boundaries and data contracts.
5. Add or update tests for new domain logic.
6. Run `ruff check .` and `pytest` before claiming completion.
7. Report honestly what was not tested on real hardware.

## Hard prohibitions

- Do not add ROS or ROS2.
- Do not combine camera, detection, pose, UI, communication, and robot control in one script.
- Do not hard-code camera calibration, tag size, camera index, COM port, or user-specific absolute paths.
- Do not produce pose when calibration is invalid.
- Do not output stale pose as current data after tag loss.
- Do not add UART before Phase 5.
- Do not add robot control before Phase 6.
- Do not silently change public data contracts.
- Do not claim tests or hardware validation that were not performed.

## Current next task

Implement **Phase 0 — Project Foundation** exactly as specified in README. Do not open the camera or invoke the AprilTag detector in Phase 0.
