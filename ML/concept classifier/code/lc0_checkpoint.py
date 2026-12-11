"""Download, verify, and extract the pinned Lc0 T1-256x10 encoder."""

import hashlib
from pathlib import Path
import tempfile
from urllib.request import urlopen

import onnx
from onnx2torch import convert
from torch import nn


CHECKPOINT_NAME = "t1-256x10-distilled-swa-2432500.onnx"
CHECKPOINT_URL = (
    "https://huggingface.co/lczerolens/"
    "t1-256x10-distilled-swa-2432500/resolve/c7b3675/model.onnx"
)
CHECKPOINT_SHA256 = "a5cf50f8d5e08c1f42c9a30bdcbd3a2deeef209f24ca4104d4170eda1b193bad"
DEFAULT_CHECKPOINT = Path(__file__).resolve().parents[1] / "data" / "pretrained" / CHECKPOINT_NAME
INPUT_NAME = "/input/planes"
ENCODER_OUTPUT_NAME = "/encoder9/ln2"


def verify_checkpoint(path: Path) -> None:
    with path.open("rb") as checkpoint:
        digest = hashlib.file_digest(checkpoint, "sha256").hexdigest()
    if digest != CHECKPOINT_SHA256:
        raise ValueError(
            f"Unexpected checkpoint SHA-256 for {path}. "
            "This encoder supports the pinned T1-256x10 ONNX export only. "
            f"Expected {CHECKPOINT_SHA256}, got {digest}."
        )


def download_checkpoint(cache_dir: str | Path | None = None) -> Path:
    """Cache missing weights atomically; loading also verifies existing files."""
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
            verify_checkpoint(temporary)
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return path


def load_encoder(checkpoint_path: str | Path) -> nn.Module:
    """Convert the local encoder graph, excluding policy, value, and moves-left heads."""
    path = Path(checkpoint_path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(
            f"Lc0 checkpoint not found: {path}. "
            "Call ChessformerEncoder.from_pretrained() to download it."
        )
    verify_checkpoint(path)

    model = onnx.shape_inference.infer_shapes(onnx.load(path))
    encoder_graph = onnx.utils.Extractor(model).extract_model(
        [INPUT_NAME], [ENCODER_OUTPUT_NAME]
    )
    return convert(encoder_graph)
