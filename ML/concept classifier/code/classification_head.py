"""Trainable 23-concept MLP for frozen 64 x 256 board embeddings."""

import torch
from torch import nn


class ClassificationHead(nn.Module):
    """Map square embeddings (B, 64, 256) to raw concept logits (B, 23)."""

    def __init__(self) -> None:
        super().__init__()

        self.mlp = nn.Sequential(
            # Flatten the 64 square embeddings.
            nn.Flatten(start_dim=1),

            # Hidden layers
            nn.Linear(64 * 256, 256),
            nn.GELU(),
            nn.Linear(256, 128),
            nn.GELU(),

            # Independent concept logits
            nn.Linear(128, 23),
        )

    def forward(self, embeddings: torch.Tensor) -> torch.Tensor:
        if embeddings.ndim != 3 or embeddings.shape[1:] != (64, 256):
            raise ValueError(
                f"Expected [batch, 64, 256] embeddings, got {tuple(embeddings.shape)}."
            )

        return self.mlp(embeddings)
