"""Operator-facing data projections may not disclose source credentials."""

from __future__ import annotations


def test_operator_config_only_contains_approved_camera_and_slot_fields() -> None:
    from tunglam_apriltag.web.operator_projection import project_operator_config

    mapping = {
        "schema_version": 2,
        "tag_families": ["tag36h11"],
        "warehouse": {"rows": 5, "columns": 5},
        "cameras": [
            {
                "id": "live-a",
                "label": "Live A",
                "zone": "front",
                "resolution_mode": "auto",
                "width": 1920,
                "height": 1080,
                "fps": 15,
                "enabled": True,
                "role": "live_monitor",
                "ptz_enabled": True,
                "source": "rtsp://operator:camera-secret@host/stream",
                "detector_mode": "bit_match",
                "onvif_password": "camera-secret",
            }
        ],
        "slots": [
            {
                "id": "R1C1",
                "row": 1,
                "column": 1,
                "tag_id": 1,
                "enabled": True,
                "views": [{"camera_id": "live-a", "reference": "pixel-secret"}],
                "reference_source": "pixel-secret",
            }
        ],
        "output": {"mqtt_password": "mqtt-secret"},
    }

    public = project_operator_config(mapping)

    assert set(public) == {"schema_version", "tag_families", "warehouse", "cameras", "slots"}
    assert public["cameras"] == [
        {
            "id": "live-a",
            "label": "Live A",
            "zone": "front",
            "resolution_mode": "auto",
            "width": 1920,
            "height": 1080,
            "fps": 15,
            "enabled": True,
            "role": "live_monitor",
            "ptz_enabled": True,
        }
    ]
    assert public["slots"][0]["views"] == [{"camera_id": "live-a"}]
    assert "secret" not in repr(public)


def test_public_status_allowlist_strips_nested_detection_and_system_diagnostics() -> None:
    from tunglam_apriltag.web.operator_projection import project_public_status

    admin = {
        "version": "1.2.3",
        "cameras": [
            {
                "id": "live-a",
                "label": "Live A",
                "state": "online",
                "source": "rtsp://camera-secret@host",
                "capture_fps": 20.0,
                "overlay": {
                    "frame_width": 800,
                    "frame_height": 600,
                    "detections": [
                        {
                            "id": 42,
                            "visible": True,
                            "confidence_percent": 90.0,
                            "matcher_reference": "pixel-secret",
                            "geometry": {
                                "status": "OK",
                                "current_corners": [[0, 0], [1, 0]],
                                "reference_path": "/private/pixel-secret",
                            },
                        },
                        {"malformed": "secret"},
                        "bad detection",
                    ],
                },
            }
        ],
        "warehouse": {
            "generated_at": "today",
            "rows": 5,
            "columns": 5,
            "matrix": [["UNKNOWN"]],
            "state_age_s": [[None]],
            "view_health": [[[]]],
            "summary": {"UNKNOWN": 1},
            "diagnostics": "mqtt-secret",
        },
        "private_integrations": {"mqtt_token": "mqtt-secret"},
    }

    public = project_public_status(admin, include_diagnostics=False)

    assert public["version"] == "1.2.3"
    assert public["cameras"][0]["state"] == "online"
    assert "source" not in public["cameras"][0]
    assert "capture_fps" not in public["cameras"][0]
    assert public["cameras"][0]["overlay"]["detections"][0]["geometry"] == {
        "status": "OK",
        "current_corners": [[0, 0], [1, 0]],
    }
    assert "private_integrations" not in public
    assert "diagnostics" not in public["warehouse"]
    assert "secret" not in repr(public)


def test_admin_status_projection_keeps_original_diagnostics_by_identity() -> None:
    from tunglam_apriltag.web.operator_projection import project_public_status

    data = {"cameras": [{"source": "internal"}], "warehouse": {"debug": True}}
    assert project_public_status(data, include_diagnostics=True) is data
