"""Opt-in recognition qualification tools, isolated from live operation."""

from .commissioning import LiveQualificationCommissioning, QualificationCaptureError
from .fault_injection import (
    SAFETY_INVARIANTS,
    FaultInjectionReport,
    FaultScenarioResult,
    run_fault_injection,
)
from .image_quality import (
    FrozenFrameTracker,
    ImageQualityGate,
    ImageQualityResult,
    ImageQualityStatus,
    ImageQualityThresholds,
    assess_image_quality,
)
from .live_tap import LiveQualificationTap, LiveQualificationTapConfig
from .metrics import evaluate, release_gate
from .models import GroundTruthState, PredictionState, RecognitionSample
from .recorder import QualificationRecorder
from .release import build_release_manifest, export_release_manifest, source_fingerprint
from .shadow import (
    FullAprilTagMarginPolicy,
    PartialTagThresholdPolicy,
    RecordedPredictionPolicy,
    compare_policies,
    score_policy,
)
from .stress import SoakPolicy, analyze_soak_checkpoints, run_accelerated_stress

__all__ = [
    "GroundTruthState",
    "FrozenFrameTracker",
    "FaultInjectionReport",
    "FaultScenarioResult",
    "ImageQualityResult",
    "ImageQualityGate",
    "ImageQualityStatus",
    "ImageQualityThresholds",
    "LiveQualificationTap",
    "LiveQualificationTapConfig",
    "LiveQualificationCommissioning",
    "PredictionState",
    "QualificationRecorder",
    "build_release_manifest",
    "export_release_manifest",
    "source_fingerprint",
    "QualificationCaptureError",
    "RecognitionSample",
    "evaluate",
    "release_gate",
    "assess_image_quality",
    "run_fault_injection",
    "SAFETY_INVARIANTS",
    "RecordedPredictionPolicy",
    "FullAprilTagMarginPolicy",
    "PartialTagThresholdPolicy",
    "score_policy",
    "compare_policies",
    "SoakPolicy",
    "analyze_soak_checkpoints",
    "run_accelerated_stress",
]

