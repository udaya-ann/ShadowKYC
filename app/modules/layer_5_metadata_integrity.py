"""
Layer 5 – Video Metadata & Compression Integrity (Lightweight, OpenCV-only)
Runs once per video (prepare), then attaches a stable "clean score" per frame.
"""
from typing import Dict, List


class MetadataIntegrityChecker:
    def __init__(self):
        self.meta_score = 1.0
        self.flags: List[str] = []
        self.details: Dict = {}

    def prepare(self, video_path: str, video_meta: Dict):
        """
        Compute metadata integrity score once.
        video_meta comes from orchestrator (_read_video_meta) and uses OpenCV.
        """
        self.flags = []
        self.details = dict(video_meta or {})
        fps = float(video_meta.get("fps") or 0.0)
        w = int(video_meta.get("width") or 0)
        h = int(video_meta.get("height") or 0)
        n = int(video_meta.get("frame_count") or 0)

        score = 1.0

        # FPS sanity
        if fps <= 0.0:
            score -= 0.25
            self.flags.append("L5_META_NO_FPS")
        elif fps < 15.0 or fps > 90.0:
            score -= 0.20
            self.flags.append("L5_META_FPS_ANOMALY")

        # Resolution sanity
        if w == 0 or h == 0:
            score -= 0.25
            self.flags.append("L5_META_NO_RESOLUTION")
        elif w < 240 or h < 240:
            score -= 0.15
            self.flags.append("L5_META_LOW_RESOLUTION")

        # Frame count sanity
        if n <= 0:
            score -= 0.10
            self.flags.append("L5_META_NO_FRAMECOUNT")

        self.meta_score = max(0.0, min(1.0, score))

    def process(self, frame_data):
        """
        Attach meta score and flags to each frame (cheap).
        """
        frame_data.metadata["l5_meta_score"] = self.meta_score
        frame_data.metadata["l5_meta_details"] = self.details

        # Only add these flags if they matter (avoid spamming)
        if self.meta_score < 0.85:
            for f in self.flags:
                if f not in frame_data.flags:
                    frame_data.flags.append(f)