"""Frozen, headless Lc0 T1-256x10 encoder exposed as a PyTorch module.

The checkpoint is an ONNX export of t1-256x10-distilled-swa-2432500.
Only the graph through the final encoder normalization is converted to
PyTorch: policy, value, and moves-left heads are never instantiated.
This is Lc0's 10-layer transformer, not the paper's separate CF-6M model.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile
from urllib.request import urlopen

import onnx
from onnx2torch import convert
import torch
from torch import Tensor, nn


CHECKPOINT_NAME = "t1-256x10-distilled-swa-2432500.onnx"
CHECKPOINT_URL = (
    "https://huggingface.co/lczerolens/"
    "t1-256x10-distilled-swa-2432500/resolve/c7b3675/model.onnx"
)
CHECKPOINT_SHA256 = "a5cf50f8d5e08c1f42c9a30bdcbd3a2deeef209f24ca4104d4170eda1b193bad"
DEFAULT_CHECKPOINT = Path(__file__).resolve().parents[1] / "data" / "pretrained" / CHECKPOINT_NAME
INPUT_NAME = "/input/planes"
ENCODER_OUTPUT_NAME = "/encoder9/ln2"


def _verify_checkpoint(path: Path) -> None:
    with path.open("rb") as checkpoint:
        digest = hashlib.file_digest(checkpoint, "sha256").hexdigest()
    if digest != CHECKPOINT_SHA256:
        raise ValueError(
            f"Unexpected checkpoint SHA-256 for {path}. "
            "This encoder supports the pinned T1-256x10 ONNX export only. "
            f"Expected {CHECKPOINT_SHA256}, got {digest}."
        )


class ChessformerEncoder(nn.Module):
    """Load a pretrained encoder and return unpooled square embeddings.

    Args:
        checkpoint_path: Local path to the pinned ONNX checkpoint. Use
            ``from_pretrained()`` to download it when it is not cached.

    Input: float tensor shaped ``[B, 112, 8, 8]`` (Lc0 planes), or the
        equivalent ``[B, 64, 112]`` square-major tensor. Inputs must already
        use Lc0's classical encoding, history, side-to-move orientation,
        and feature scaling; this class does not convert FENs or boards.
    Output: ``[B, 64, 256]``, in the input's square order.

    The embedding, gates, positional features, smolgen, all ten transformer
    blocks, and final normalization are preserved. ``train()`` keeps the
    encoder in evaluation mode, including when called on a parent module.
    ``forward()`` disables autograd without creating inference-only tensors,
    so the result can be used directly to train a downstream head.
    """

    def __init__(self, checkpoint_path: str | Path = DEFAULT_CHECKPOINT) -> None:
        super().__init__()
        path = Path(checkpoint_path).expanduser()
        if not path.is_file():
            raise FileNotFoundError(
                f"Lc0 checkpoint not found: {path}. "
                "Call ChessformerEncoder.from_pretrained() to download it."
            )
        _verify_checkpoint(path)

        model = onnx.shape_inference.infer_shapes(onnx.load(path))
        encoder_graph = onnx.utils.Extractor(model).extract_model(
            [INPUT_NAME], [ENCODER_OUTPUT_NAME]
        )
        self.encoder = convert(encoder_graph)
        self.requires_grad_(False)
        self.train(False)

    @classmethod
    def from_pretrained(cls, cache_dir: str | Path | None = None) -> ChessformerEncoder:
        """Download the pinned checkpoint once, verify it, and load the encoder.

        An existing cache is verified too; a corrupt or different file raises
        an error rather than silently loading random or incompatible weights.
        No download occurs on module import or in ``forward``.
        """
        directory = DEFAULT_CHECKPOINT.parent if cache_dir is None else Path(cache_dir).expanduser()
        path = directory / CHECKPOINT_NAME
        if not path.exists():
            directory.mkdir(parents=True, exist_ok=True)
            temporary: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as target:
                    temporary = Path(target.name)
                    with urlopen(CHECKPOINT_URL, timeout=60) as response:
                        while chunk := response.read(1024 * 1024):
                            target.write(chunk)
                _verify_checkpoint(temporary)
                temporary.replace(path)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        return cls(path)

    def train(self, mode: bool = True) -> ChessformerEncoder:
        """Keep the complete pretrained encoder frozen and in eval mode."""
        super().train(False)
        self.requires_grad_(False)
        return self

    @torch.no_grad()
    def forward(self, positions: Tensor) -> Tensor:
        if not positions.is_floating_point():
            raise TypeError("Encoder inputs must be floating-point Lc0 features.")
        if positions.ndim == 3 and tuple(positions.shape[1:]) == (64, 112):
            positions = positions.transpose(1, 2).reshape(-1, 112, 8, 8)
        elif positions.ndim != 4 or tuple(positions.shape[1:]) != (112, 8, 8):
            raise ValueError(
                "Expected [batch, 112, 8, 8] or [batch, 64, 112], "
                f"got {tuple(positions.shape)}."
            )
        if positions.shape[0] == 0:
            raise ValueError("Encoder inputs must contain at least one position.")
        # Lc0's export flattens batch and square axes within the encoder.
        return self.encoder(positions).reshape(positions.shape[0], 64, 256)
