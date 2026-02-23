import cv2
import secrets
import time
import numpy as np
from pathlib import Path
from typing import List, Dict, Any, Optional

from app.core.types import FrameData, SessionReport

# Layer 1 – Temporal Liveness
from app.modules.layer_1_temporal_liveness import TemporalLivenessEngine
# Layer 2 – Face Match
from app.modules.layer_2_face_match import FaceMatchMonitor
# Layer 3 – Texture Artifact
from app.modules.layer_3_texture_artifact import TextureArtifactDetector
# Layer 4 – Geometry Integrity (mediapipe landmark analysis)
from app.modules.layer_4_geometry import GeometryIntegrityChecker
# Layer 5 – Metadata / Compression Integrity
from app.modules.layer_5_metadata_integrity import MetadataIntegrityChecker
# Layer 6 – Environment & Background Consistency
from app.modules.layer_6_environment import EnvironmentIntegrityChecker
# Layer 8 – Deepfake CNN (trained ResNet18)
from app.modules.layer_8_deepfake_cnn import DeepfakeCNNDetector, DeepfakeCNNConfig


class KYCOrchestrator:
    """
    Central pipeline for processing frames through all layers.
    """

    def __init__(self):

        # ----- Initialize all layers -----
        self.l1 = TemporalLivenessEngine()
        self.l2 = FaceMatchMonitor()
        self.l3 = TextureArtifactDetector()
        self.l4 = GeometryIntegrityChecker()
        self.l5 = MetadataIntegrityChecker()
        self.l6_env = EnvironmentIntegrityChecker()

        # ----- Deepfake CNN (ResNet18 trained model) -----
        self.l8_deepfake = DeepfakeCNNDetector(
            DeepfakeCNNConfig(
                model_path=Path("app/models/deepfake_resnet18.pth"),
                threshold=0.60,
            )
        )

        print("Orchestrator: All layers initialized")

    # ------------------------------------------------------------------

    def process_frame(self, frame_data: FrameData) -> FrameData:
        """
        Process a single frame safely across all layers.
        """
        self._safe(self.l1.process, frame_data, "L1")
        self._safe(self.l2.process, frame_data, "L2")
        self._safe(self.l3.process, frame_data, "L3")
        self._safe(self.l4.process, frame_data, "L4")
        self._safe(self.l5.process, frame_data, "L5")
        self._safe(self.l6_env.process, frame_data, "L6_ENV")
        self._safe(self.l8_deepfake.process, frame_data, "L8_DEEPFAKE")
        return frame_data

    def set_id_reference(self, image_bgr: np.ndarray):
        """Pass the ID photo/selfie to the face match monitor."""
        self.l2.set_reference_image(image_bgr)

    # ------------------------------------------------------------------

    def process_sequence(self, frames: List[FrameData]) -> List[FrameData]:
        """
        Process full video sequence.
        """
        return [self.process_frame(f) for f in frames]

    # ------------------------------------------------------------------

    def _safe(self, fn, frame_data: FrameData, name: str):
        """
        Prevent one layer failure from breaking pipeline.
        """
        try:
            fn(frame_data)
        except Exception as e:
            frame_data.metadata[f"{name}_error"] = str(e)


# ──────────────────────────────────────────────────────────────────────────────
# SessionOrchestrator
# Higher-level orchestrator used by main.py WebSocket endpoints and the
# /analyze-session HTTP endpoint.  Wraps KYCOrchestrator and maintains per-
# session statistics, risk scoring, and SessionReport generation.
# ──────────────────────────────────────────────────────────────────────────────

class SessionOrchestrator:
    """
    Session-level orchestrator: drives live WebSocket sessions and
    post-upload video analysis.
    """

    # Risk thresholds — tuned so that:
    #   real videos  → LOW_RISK   (CNN fake_prob typically < 0.40)
    #   fake videos  → HIGH_RISK  (CNN fake_prob typically > 0.60)
    _RISK_LOW  = 0.30   # below this → LOW_RISK
    _RISK_HIGH = 0.45   # at/above this → HIGH_RISK  (was 0.60 — too lenient)

    def __init__(self):
        self.session_id: str = secrets.token_hex(6)
        self._kyc = KYCOrchestrator()

        # Accumulated frame results
        self._frame_results: List[Dict[str, Any]] = []
        self._suspicious_timestamps: List[float] = []
        self._evidence_paths: List[str] = []
        self._flagged_count: int = 0
        self._frame_index: int = 0
        self._started_at: float = time.time()

    def set_id_reference(self, image_bgr: np.ndarray):
        """Propagate ID photo for face matching."""
        self._kyc.set_id_reference(image_bgr)

    # ── Live session API ──────────────────────────────────────────────────────

    def process_single_frame(self, frame_bgr: np.ndarray, timestamp: float) -> Dict[str, Any]:
        """
        Process one BGR frame and return a per-frame result dict consumed by
        the WebSocket broadcast.
        """
        fd = FrameData(image=frame_bgr, timestamp_sec=timestamp)
        self._kyc.process_frame(fd)
        self._frame_index += 1

        # ── compute per-frame quality (blur + brightness) ──────────────────
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        blur_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        brightness = float(gray.mean())
        quality = min(1.0, blur_var / 200.0) * min(1.0, brightness / 80.0)

        # ── aggregate risk from layer scores ──────────────────────────────
        meta = fd.metadata
        deepfake_p = fd.deepfake_probability or 0.0

        # Support layers: only count *anomaly excess* above expected baseline
        # (baseline 0.75 = typical score for a normal real-world video)
        BASELINE   = 0.75
        liveness_s = fd.liveness_score or meta.get("l1_liveness_score", BASELINE)
        artifact_s = fd.artifact_score  or meta.get("l3_artifact_score", BASELINE)
        geometry_s = meta.get("l4_geometry_score", BASELINE)
        env_s      = meta.get("l6_env_score",      BASELINE)

        # Excess anomaly = how much each layer *exceeds* baseline degradation
        def excess(score: float) -> float:
            return max(0.0, (BASELINE - score) / BASELINE)

        support_risk = (
            excess(liveness_s) * 0.12 +
            excess(artifact_s) * 0.10 +
            excess(geometry_s) * 0.07 +
            excess(env_s)      * 0.06
        )  # max contribution ≈ 0.35 when all layers fully saturated

        # CNN is the primary signal (65% weight)
        # Apply a non-linear confidence boost:
        #   when CNN fake_prob > 0.60 (its own threshold), amplify by 1.4×
        #   so a confident 0.65 fake_p → raw_cnn = 0.65*1.4 = 0.91  → dominant HIGH
        CNN_WEIGHT       = 0.65
        CNN_BOOST_CUTOFF = 0.60
        CNN_BOOST_FACTOR = 1.40

        raw_cnn = deepfake_p * CNN_BOOST_FACTOR if deepfake_p > CNN_BOOST_CUTOFF else deepfake_p
        raw_cnn = min(raw_cnn, 1.0)

        layer_risk = raw_cnn * CNN_WEIGHT + support_risk * (1.0 - CNN_WEIGHT)
        layer_risk = float(np.clip(layer_risk, 0.0, 1.0))

        is_flagged = bool(fd.flags) or layer_risk > self._RISK_HIGH
        if is_flagged:
            self._flagged_count += 1
            self._suspicious_timestamps.append(timestamp)

        result = {
            "frame_index":      self._frame_index,
            "timestamp":        timestamp,
            "quality":          round(quality, 3),
            "deepfake_prob":    round(deepfake_p, 3),
            "liveness_score":   round(float(liveness_s), 3),
            "artifact_score":   round(float(artifact_s), 3),
            "geometry_score":   round(float(geometry_s), 3),
            "env_score":        round(float(env_s), 3),
            "layer_risk":       round(layer_risk, 3),
            "flags":            fd.flags,
            "is_flagged":       is_flagged,
            "metadata":         {k: v for k, v in meta.items()
                                 if not isinstance(v, np.ndarray)},
        }
        self._frame_results.append(result)
        return result

    def get_current_stats(self) -> Dict[str, Any]:
        """
        Return live aggregate statistics for the Tenant dashboard.
        """
        if not self._frame_results:
            return {"risk_pct": 0, "flagged_frames": 0, "total_frames": 0,
                    "classification": "UNKNOWN", "avg_deepfake_prob": 0.0}

        avg_risk  = float(np.mean([r["layer_risk"] for r in self._frame_results]))
        avg_df    = float(np.mean([r["deepfake_prob"] for r in self._frame_results]))
        risk_pct  = int(round(avg_risk * 100))
        cls       = self._classify(avg_risk)

        return {
            "risk_pct":          risk_pct,
            "avg_risk":          round(avg_risk, 3),
            "avg_deepfake_prob": round(avg_df, 3),
            "flagged_frames":    self._flagged_count,
            "total_frames":      self._frame_index,
            "classification":    cls,
        }

    def finalize_live_session(self) -> SessionReport:
        """
        Compute final SessionReport from all accumulated frames.
        """
        return self._build_report()

    # ── Post-upload analysis (HTTP /analyze-session) ──────────────────────────

    def start_session(self, video_path: str) -> SessionReport:
        """
        Analyse a saved video file end-to-end and return a SessionReport.
        """
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            raise ValueError(f"Cannot open video: {video_path}")

        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        frame_idx = 0
        sample_every = max(1, int(fps / 5))          # analyse ~5 fps

        # Feed metadata to L5
        meta = {
            "fps":         fps,
            "width":       int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            "height":      int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            "frame_count": int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),
        }
        self._kyc.l5.prepare(video_path, meta)

        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if frame_idx % sample_every == 0:
                ts = frame_idx / fps
                self.process_single_frame(frame, ts)
            frame_idx += 1

        cap.release()
        return self._build_report()

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _classify(self, risk: float) -> str:
        if risk >= self._RISK_HIGH:
            return "HIGH_RISK"
        elif risk >= self._RISK_LOW:
            return "MEDIUM_RISK"
        return "LOW_RISK"

    def _build_report(self) -> SessionReport:
        if not self._frame_results:
            # Empty session guard
            return SessionReport(
                session_id=self.session_id,
                risk_score=0.0,
                risk_pct=0,
                classification="UNKNOWN",
                recommendation="No frames were analysed.",
                layer_scores={},
                reason_codes=[],
                top_suspicious_timestamps=[],
                flagged_frame_count=0,
                evidence_frames=[],
                deepfake_probability=0.0,
            )

        avg_risk = float(np.mean([r["layer_risk"]    for r in self._frame_results]))
        avg_df   = float(np.mean([r["deepfake_prob"] for r in self._frame_results]))
        avg_live = float(np.mean([r["liveness_score"] for r in self._frame_results]))
        avg_art  = float(np.mean([r["artifact_score"] for r in self._frame_results]))
        avg_geo  = float(np.mean([r["geometry_score"] for r in self._frame_results]))
        avg_env  = float(np.mean([r["env_score"]      for r in self._frame_results]))

        cls = self._classify(avg_risk)

        recommendations = {
            "LOW_RISK":    "Session appears genuine. Recommended: Approve.",
            "MEDIUM_RISK": "Some anomalies detected. Recommended: Manual review.",
            "HIGH_RISK":   "High risk of fraud detected. Recommended: Reject.",
        }

        # Collect all unique flags
        all_flags: List[str] = []
        for r in self._frame_results:
            for f in r.get("flags", []):
                if f not in all_flags:
                    all_flags.append(f)

        top_ts = sorted(self._suspicious_timestamps)[:10]

        return SessionReport(
            session_id=self.session_id,
            risk_score=round(avg_risk, 4),
            risk_pct=int(round(avg_risk * 100)),
            classification=cls,
            recommendation=recommendations[cls],
            layer_scores={
                "deepfake":  round(avg_df,   3),
                "liveness":  round(avg_live, 3),
                "artifact":  round(avg_art,  3),
                "geometry":  round(avg_geo,  3),
                "env":       round(avg_env,  3),
            },
            reason_codes=all_flags[:20],
            top_suspicious_timestamps=top_ts,
            flagged_frame_count=self._flagged_count,
            evidence_frames=self._evidence_paths,
            deepfake_probability=round(avg_df, 4),
            liveness_score=round(avg_live, 4),
        )