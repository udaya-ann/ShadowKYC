"""
Layer 8 – Deepfake CNN (ResNet18)
Purpose: Run a trained PyTorch image classifier on face ROI / frame and output fake probability.

Output:
  - frame_data.deepfake_probability (0.0–1.0)  (higher => more likely deepfake)
  - Adds flag 'L8_CNN_DEEPFAKE_HIGH' when probability crosses threshold
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from PIL import Image
from torchvision import models, transforms

from app.core.types import FrameData


@dataclass
class DeepfakeCNNConfig:
    model_path: Path
    threshold: float = 0.60  # tune 0.55–0.70 depending on strictness


class DeepfakeCNNDetector:
    """Loads the trained .pth once and scores frames."""

    def __init__(self, cfg: DeepfakeCNNConfig):
        self.cfg = cfg
        self.device = "cuda" if torch.cuda.is_available() else "cpu"

        if not cfg.model_path.exists():
            raise FileNotFoundError(f"Deepfake CNN model not found: {cfg.model_path}")

        # Must match training: ResNet18, 2 classes (Fake=0, Real=1)
        self.model = models.resnet18(weights=None)
        self.model.fc = nn.Linear(self.model.fc.in_features, 2)

        # weights_only=True avoids torch pickle warning on newer versions
        state = torch.load(str(cfg.model_path), map_location=self.device, weights_only=True)
        self.model.load_state_dict(state)
        self.model.eval().to(self.device)

        self.tfm = transforms.Compose([
            transforms.Resize((224, 224)),
            transforms.ToTensor(),
            transforms.Normalize([0.485, 0.456, 0.406],
                                 [0.229, 0.224, 0.225]),
        ])

        print(f"L8-DeepfakeCNN: loaded {cfg.model_path.name} on {self.device}")

    def _bgr_to_pil(self, img_bgr: np.ndarray) -> Image.Image:
        # img_bgr is OpenCV-style BGR uint8
        img_rgb = img_bgr[..., ::-1]
        return Image.fromarray(img_rgb.astype(np.uint8))

    def score(self, frame_bgr: np.ndarray) -> float:
        """Return fake probability in [0,1]."""
        pil = self._bgr_to_pil(frame_bgr).convert("RGB")
        x = self.tfm(pil).unsqueeze(0).to(self.device)

        with torch.no_grad():
            out = self.model(x)
            probs = torch.softmax(out, dim=1)[0]
            fake_prob = float(probs[0].item())  # class 0 = Fake

        return fake_prob

    def process(self, frame_data: FrameData) -> None:
        """Attach deepfake probability + flags to FrameData."""
        img = frame_data.face_roi if frame_data.face_roi is not None else frame_data.image

        try:
            p_fake = self.score(img)
        except Exception as e:
            frame_data.metadata["l8_cnn_error"] = str(e)
            frame_data.deepfake_probability = 0.0
            return

        frame_data.deepfake_probability = p_fake
        frame_data.metadata["l8_cnn_fake_prob"] = p_fake

        if p_fake >= self.cfg.threshold:
            frame_data.flags.append("L8_CNN_DEEPFAKE_HIGH")