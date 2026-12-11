"""Component contracts and pretrained-encoder integration checks."""

import hashlib
from io import BytesIO
from pathlib import Path
import sys

import numpy as np
import onnx
import onnxruntime as ort
import pytest
import torch
from torch import nn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lc0_checkpoint as checkpoint_module
from chessformer_encoder import ChessformerEncoder
from classification_head import ClassificationHead
from lc0_checkpoint import DEFAULT_CHECKPOINT, ENCODER_OUTPUT_NAME


@pytest.fixture(scope="module", autouse=True)
def limit_cpu_threads():
    previous = torch.get_num_threads()
    torch.set_num_threads(4)
    yield
    torch.set_num_threads(previous)


@pytest.fixture(scope="module")
def encoder():
    if not DEFAULT_CHECKPOINT.is_file():
        pytest.skip("Cache the pretrained checkpoint to run integration tests.")
    return ChessformerEncoder(DEFAULT_CHECKPOINT)


@pytest.fixture(scope="module")
def reference_session():
    if not DEFAULT_CHECKPOINT.is_file():
        pytest.skip("Cache the pretrained checkpoint to run integration tests.")
    # Keep the ORIGINAL full network and expose its internal activation as
    # one extra output, independently of the production extraction helper.
    model = onnx.load(DEFAULT_CHECKPOINT)
    model.graph.output.append(
        onnx.helper.make_tensor_value_info(
            ENCODER_OUTPUT_NAME, onnx.TensorProto.FLOAT, [None, 256]
        )
    )
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    return ort.InferenceSession(
        model.SerializeToString(), sess_options=options, providers=["CPUExecutionProvider"]
    )


def sample_planes(batch_size):
    # Deterministic feature fixtures; FEN/history encoding is outside these
    # components. Use varied sparse planes to exercise the actual weights.
    generator = torch.Generator().manual_seed(1729)
    planes = (torch.rand(batch_size, 112, 8, 8, generator=generator) > 0.9).float()
    planes[:, 104:108] = 1.0
    planes[:, 108] = 0.0
    planes[:, 109] = 0.1
    planes[:, 110] = 0.0
    planes[:, 111] = 1.0
    return planes


@pytest.mark.parametrize("batch_size", [1, 3])
def test_encoder_matches_original_network(encoder, reference_session, batch_size):
    planes = sample_planes(batch_size)
    expected = reference_session.run(
        [ENCODER_OUTPUT_NAME], {"/input/planes": planes.numpy()}
    )[0].reshape(batch_size, 64, 256)
    actual = encoder(planes)
    assert actual.shape == (batch_size, 64, 256)
    assert torch.isfinite(actual).all()
    assert not actual.requires_grad
    # Different float32 kernel implementations accumulate small roundoff.
    np.testing.assert_allclose(actual.numpy(), expected, rtol=1e-4, atol=5e-5)


def test_square_major_input_preserves_order_and_batch(encoder):
    planes = sample_planes(3)
    square_major = planes.flatten(2).transpose(1, 2)
    assert not square_major.is_contiguous()
    torch.testing.assert_close(encoder(square_major), encoder(planes), rtol=0, atol=0)
    torch.testing.assert_close(
        encoder(planes), torch.cat([encoder(p[None]) for p in planes]),
        rtol=1e-4, atol=5e-5,
    )


def test_head_outputs_logits_and_preserves_batch():
    head = ClassificationHead()
    assert sum(p.numel() for p in head.parameters()) == 4_230_423
    assert all(p.requires_grad for p in head.parameters())
    # Make the final logits provably outside [0, 1] to catch accidental sigmoid.
    with torch.no_grad():
        head.mlp[-1].weight.zero_()
        head.mlp[-1].bias.copy_(torch.linspace(-2.0, 2.0, 23))
    logits = head(torch.randn(3, 64, 256))
    assert logits.shape == (3, 23)
    assert logits.min() < 0 and logits.max() > 1


def test_backward_updates_only_head(encoder):
    head = ClassificationHead()
    pipeline = nn.Sequential(encoder, head).train()
    assert head.training
    assert all(not module.training for module in encoder.modules())
    assert all(not p.requires_grad for p in encoder.parameters())
    before_encoder = {name: value.clone() for name, value in encoder.state_dict().items()}
    before_head = {name: value.clone() for name, value in head.state_dict().items()}
    positions = sample_planes(2).requires_grad_()
    logits = pipeline(positions)
    labels = torch.zeros(2, 23)
    labels[:, [0, 2, 7]] = 1
    optimizer = torch.optim.AdamW(pipeline.parameters(), lr=1e-3)
    optimizer.zero_grad()
    loss = nn.BCEWithLogitsLoss()(logits, labels)
    loss.backward()
    assert positions.grad is None
    assert all(p.grad is None for p in encoder.parameters())
    assert all(p.grad is not None and torch.isfinite(p.grad).all() for p in head.parameters())
    optimizer.step()
    for name, value in encoder.state_dict().items():
        assert torch.equal(value, before_encoder[name]), name
    assert any(not torch.equal(value, before_head[name]) for name, value in head.state_dict().items())


def test_no_original_heads_in_encoder(encoder):
    names = [name.lower() for name, _ in encoder.named_modules()]
    names.extend(name.lower() for name in encoder.state_dict())
    assert not any(token in name for name in names for token in ("policy", "value", "mlh"))
    assert "encoder9" in str(encoder.encoder.graph)


@pytest.mark.parametrize("shape", [(64, 256), (2, 256), (2, 64, 112), (2, 63, 256)])
def test_head_rejects_wrong_shapes(shape):
    with pytest.raises(ValueError, match="Expected"):
        ClassificationHead()(torch.zeros(shape))


@pytest.mark.parametrize("shape", [(112, 8, 8), (2, 112, 64), (2, 64, 256), (0, 112, 8, 8)])
def test_encoder_rejects_wrong_shapes(encoder, shape):
    with pytest.raises(ValueError):
        encoder(torch.zeros(shape))


def test_encoder_rejects_integer_inputs(encoder):
    with pytest.raises(TypeError, match="floating-point"):
        encoder(torch.zeros(1, 112, 8, 8, dtype=torch.int64))


def test_missing_checkpoint_does_not_download(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Constructor must not access the network.")
    monkeypatch.setattr(checkpoint_module, "urlopen", forbidden)
    with pytest.raises(FileNotFoundError, match="from_pretrained"):
        ChessformerEncoder(tmp_path / "missing.onnx")


def test_wrong_checkpoint_is_rejected_before_parsing(tmp_path):
    path = tmp_path / "wrong.onnx"
    path.write_bytes(b"not the selected Lc0 checkpoint")
    with pytest.raises(ValueError, match="SHA-256"):
        ChessformerEncoder(path)


def test_invalid_download_does_not_leave_cached_file(tmp_path, monkeypatch):
    monkeypatch.setattr(checkpoint_module, "urlopen", lambda *a, **k: BytesIO(b"incomplete"))
    with pytest.raises(ValueError, match="SHA-256"):
        ChessformerEncoder.from_pretrained(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_download_cache_and_checksum(tmp_path, monkeypatch):
    payload = b"download fixture"
    monkeypatch.setattr(checkpoint_module, "CHECKPOINT_SHA256", hashlib.sha256(payload).hexdigest())
    calls = []
    def download(url, **kwargs):
        calls.append(url)
        return BytesIO(payload)
    monkeypatch.setattr(checkpoint_module, "urlopen", download)

    class CheckpointReader(ChessformerEncoder):
        def __init__(self, path):
            nn.Module.__init__(self)
            checkpoint_module.verify_checkpoint(path)
            self.path = path

    first = CheckpointReader.from_pretrained(tmp_path)
    second = CheckpointReader.from_pretrained(tmp_path)
    assert first.path == second.path
    assert first.path.read_bytes() == payload
    assert len(calls) == 1
