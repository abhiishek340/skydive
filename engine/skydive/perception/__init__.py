"""Screen capture: continuous, change-gated, downscaled, timestamped frames."""

from skydive.perception.change_gate import ChangeGate, diff_score, downscale, encode_jpeg, fit_size
from skydive.perception.frame_ring import FrameRing

__all__ = ["ChangeGate", "FrameRing", "diff_score", "downscale", "encode_jpeg", "fit_size"]
