"""Trainable 23-concept MLP for frozen 64 x 256 board embeddings."""

from torch import Tensor, nn


class ClassificationHead(nn.Module):
    """Flatten square embeddings and return 23 independent concept logits.

    Architecture: 16384 -> 256 -> GELU -> 128 -> GELU -> 23.
    Weights use PyTorch's default random initialization and are trainable.
    Pass the logits directly to ``nn.BCEWithLogitsLoss`` during training;
    apply ``logits.sigmoid()`` outside this class for probabilities.
    """

    def __init__(self) -> None:
        super().__init__()
        self.mlp = nn.Sequential(
            nn.Flatten(start_dim=1),
            nn.Linear(64 * 256, 256),
            nn.GELU(),
            nn.Linear(256, 128),
            nn.GELU(),
            nn.Linear(128, 23),
        )

    def forward(self, embeddings: Tensor) -> Tensor:
        """Map ``[batch, 64, 256]`` encoder features to ``[batch, 23]`` logits."""
        if embeddings.ndim != 3 or tuple(embeddings.shape[1:]) != (64, 256):
            raise ValueError(
                f"Expected [batch, 64, 256] embeddings, got {tuple(embeddings.shape)}."
            )
        return self.mlp(embeddings)
