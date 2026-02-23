"""
Layer 2 – Multi-Frame Face Match Monitoring
Purpose: Continuous face match across session + ID-to-Video verification.
Tech Stack: DeepFace (VGG-Face/ArcFace) + OpenCV
Output: L2 match score + similarity drift alerts
"""
import cv2
import numpy as np
import logging
from collections import deque
from app.core.types import FrameData

try:
    from deepface import DeepFace
    HAS_DEEPFACE = True
except ImportError:
    HAS_DEEPFACE = False
    print("⚠️ DeepFace not found. Falling back to HOG-PCA.")

class FaceMatchMonitor:
    """
    L2: Multi-Frame Face Match Monitoring & ID Verification.
    
    1. ID-to-Video Match: Compares session faces against a provided ID photo.
    2. Session Consistency: Detects face swaps or identity drift during the session.
    """

    DRIFT_THRESHOLD   = 0.35   # distance above this → drift/swap
    SWAP_THRESHOLD    = 0.55   # distance above this → high risk swap
    HISTORY_LEN       = 15

    def __init__(self):
        self.id_embedding: np.ndarray | None = None
        self.baseline_embedding: np.ndarray | None = None
        self.embedding_history: deque = deque(maxlen=self.HISTORY_LEN)
        self.frame_count = 0
        self._model_name = "VGG-Face" # Lightweight and accurate enough
        
        if HAS_DEEPFACE:
            print(f"L2-FaceMatch: DeepFace initialized with {self._model_name}")
        else:
            print("L2-FaceMatch: Using HOG-PCA fallback")

    def set_reference_image(self, image_bgr: np.ndarray) -> bool:
        """Set the ID photo / selfie reference for comparison."""
        try:
            emb = self._embed(image_bgr)
            if emb is not None:
                self.id_embedding = emb
                # Also use this as the initial session baseline
                self.baseline_embedding = emb
                return True
        except Exception as e:
            print(f"L2 Error setting reference: {e}")
        return False

    def process(self, frame_data: FrameData) -> None:
        face = frame_data.face_roi if frame_data.face_roi is not None else frame_data.image
        if face is None or face.size == 0:
            frame_data.metadata["l2_match_score"] = None
            return

        embedding = self._embed(face)
        if embedding is None:
            return

        self.frame_count += 1
        self.embedding_history.append(embedding)

        # 1. Compare against ID Reference (The main KYC check)
        id_dist = 0.0
        if self.id_embedding is not None:
            id_dist = self._cosine_distance(embedding, self.id_embedding)
            frame_data.metadata["l2_id_dist"] = round(float(id_dist), 4)
            
            # If distance to ID is too high, flag it immediately
            if id_dist > self.SWAP_THRESHOLD:
                frame_data.flags.append("L2_ID_MATCH_FAILURE")

        # 2. Compare against Session Baseline (to detect live swaps)
        if self.baseline_embedding is None:
            # Build baseline from first successful embed if no ID provided
            self.baseline_embedding = embedding
            match_score = 1.0
            session_dist = 0.0
        else:
            session_dist = self._cosine_distance(embedding, self.baseline_embedding)
            match_score = float(np.clip(1.0 - session_dist, 0.0, 1.0))

        # Flag anomalies
        if session_dist > self.SWAP_THRESHOLD:
            frame_data.flags.append("L2_FACE_SWAP_DETECTED")
            match_score = max(0.0, match_score - 0.4)
        elif session_dist > self.DRIFT_THRESHOLD:
            frame_data.flags.append("L2_IDENTITY_DRIFT")
            match_score = max(0.0, match_score - 0.2)

        frame_data.metadata["l2_match_score"] = round(match_score, 4)
        frame_data.metadata["l2_session_dist"] = round(float(session_dist), 4)

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _embed(self, face_img: np.ndarray) -> np.ndarray | None:
        """Extract face embedding using DeepFace or HOG fallback."""
        if HAS_DEEPFACE:
            try:
                # DeepFace.represent returns a list of dicts (one per face)
                results = DeepFace.represent(
                    img_path=face_img, 
                    model_name=self._model_name,
                    enforce_detection=False,
                    detector_backend='opencv'
                )
                if results and len(results) > 0:
                    return np.array(results[0]["embedding"])
            except Exception as e:
                logging.debug(f"DeepFace error: {e}")
        
        # Fallback to HOG-PCA (simplified for this shim)
        return self._embed_hog(face_img)

    def _embed_hog(self, face_img: np.ndarray) -> np.ndarray | None:
        """Lightweight HOG-based face embedding (Fallback)."""
        try:
            gray = cv2.cvtColor(face_img, cv2.COLOR_BGR2GRAY) if face_img.ndim == 3 else face_img
            resized = cv2.resize(gray, (64, 64))
            hog = cv2.HOGDescriptor((64, 64), (16, 16), (8, 8), (8, 8), 9)
            descriptor = hog.compute(resized).flatten()
            norm = np.linalg.norm(descriptor)
            return descriptor / (norm + 1e-8) if norm > 1e-8 else None
        except:
            return None

    @staticmethod
    def _cosine_distance(a: np.ndarray, b: np.ndarray) -> float:
        if a is None or b is None: return 0.0
        # DeepFace embeddings are often already normalized, but let's be safe
        a_norm = a / (np.linalg.norm(a) + 1e-8)
        b_norm = b / (np.linalg.norm(b) + 1e-8)
        dot = np.dot(a_norm, b_norm)
        return float(np.clip(1.0 - dot, 0.0, 2.0))
