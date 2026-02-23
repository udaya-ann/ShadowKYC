"""
Layer 6 – Deepfake Wrapper (compatibility shim)
This module re-exports the CNN detector from layer_8 under the legacy names
used by any older callers.  New code should import directly from layer_8.
"""
from app.modules.layer_8_deepfake_cnn import DeepfakeCNNDetector as DeepfakeLayer6
from app.modules.layer_8_deepfake_cnn import DeepfakeCNNConfig as DeepfakeSessionConfig

__all__ = ["DeepfakeLayer6", "DeepfakeSessionConfig"]