"""Frozen Lc0 T1-256x10 encoder with unpooled square embeddings."""

from __future__ import annotations

from pathlib import Path

import torch
from torch import nn

from lc0_checkpoint import DEFAULT_CHECKPOINT, download_checkpoint, load_encoder


class ChessformerEncoder(nn.Module):
    """Map Lc0 planes (B, 112, 8, 8) or tokens (B, 64, 112) to (B, 64, 256).

    Inputs must already use classical Lc0 encoding, history, and orientation.
    All ten pretrained blocks stay frozen and in evaluation mode.
    """

    def __init__(self, checkpoint_path: str | Path = DEFAULT_CHECKPOINT) -> None:
        super().__init__()

        self.encoder = load_encoder(checkpoint_path)
        self.train(False)

    @classmethod
    def from_pretrained(cls, cache_dir: str | Path | None = None) -> ChessformerEncoder:
        """Download missing weights, verify the checkpoint, and load the encoder."""
        return cls(download_checkpoint(cache_dir))

    def train(self, mode: bool = True) -> ChessformerEncoder:
        """Keep the encoder frozen and in eval mode when its parent trains."""
        super().train(False)
        self.requires_grad_(False)
        return self

    @torch.no_grad()
    def forward(self, positions: torch.Tensor) -> torch.Tensor:
        if not positions.is_floating_point():
            raise TypeError("Encoder inputs must be floating-point Lc0 features.")

        # Arrange square-major tokens as Lc0 feature planes.
        if positions.ndim == 3 and positions.shape[1:] == (64, 112):
            positions = positions.transpose(1, 2)
            positions = positions.unflatten(-1, (8, 8))
        elif positions.ndim != 4 or positions.shape[1:] != (112, 8, 8):
            raise ValueError(
                "Expected [batch, 112, 8, 8] or [batch, 64, 112], "
                f"got {tuple(positions.shape)}."
            )
        if positions.shape[0] == 0:
            raise ValueError("Encoder inputs must contain at least one position.")

        # The pretrained graph returns (B * 64, 256).
        H = self.encoder(positions)
        H = H.unflatten(0, (positions.shape[0], 64))
        return H
