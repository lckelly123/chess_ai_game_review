# Concept classifier components

`code/chessformer_encoder.py` exposes `ChessformerEncoder`, a frozen PyTorch
module returning `[batch, 64, 256]`. `code/classification_head.py` exposes
`ClassificationHead`, the trainable `16384 -> 256 -> 128 -> 23` MLP with GELU
between hidden layers. It returns logits for `BCEWithLogitsLoss`.

`code/lc0_checkpoint.py` handles checkpoint downloading, verification, and
ONNX graph extraction. The architecture modules keep their layer setup and
tensor flow separate from that loading code.

`data/` holds positions, labels, splits, and cached pretrained weights.
`results/` is reserved for your notebook's classifier checkpoints and metrics.
Their contents are ignored by Git. There is no training loop or notebook yet.

## Raw training data

The local `data/` directory contains a frozen database snapshot and a fixed
train/validation split:

- `source.json`: exported labeled middlegame rows from `similarity_positions`,
  including the original label metadata and snapshot time/counts.
- `train.jsonl`: 3,250 examples, each containing `fen` and a 23-entry `target`.
- `validation.jsonl`: the remaining eligible examples (546 in the current snapshot).
- `metadata.json`: concept ordering, schema version, source/file hashes, split
  seed, preparation dependency versions, and positive counts for every concept.

The snapshot was read in a single read-only, repeatable-read PostgreSQL
transaction. It contains 3,796 labeled middlegames out of 3,813; the 17 unlabeled
middlegames are excluded. Completed all-zero targets are retained. These files
store raw FENs; conversion into Lc0 input planes belongs to the later data loader.

To reproduce the split from the saved snapshot, install `requirements-data.txt`
and run from the repository root:

```text
python "ML/concept classifier/code/prepare_data.py" --output-dir "ML/concept classifier/data/reproduced"
```

The defaults are 3,250 training examples and seed 42. Use `--source` to select
another snapshot with the same `metadata`/`positions` structure. Existing split
files are preserved unless `--overwrite` is explicitly supplied.

Preparation validates labels, canonicalizes and deduplicates equivalent FENs,
and rejects conflicting targets. Iterative multi-label stratification balances
concepts and all-zero targets. If its size differs slightly from the requested
count, a deterministic adjustment minimizes weighted label-count error while
preserving categories already present in both sets. Source game IDs are not
stored in this corpus, so splitting by source game is unavailable.

Dataset preparation tests require `requirements-data.txt` and pytest:

```text
python -m pytest "ML/concept classifier/code/tests/test_prepare_data.py" -q
```

## Setup and notebook use

Requires Python 3.11+ (validated with Python 3.11, torch 2.6.0,
torchvision 0.21.0, ONNX 1.17.0, and onnx2torch 1.5.15 on CPU).
Install `requirements.txt` into your notebook environment, selecting the
appropriate torch/torchvision build if using CUDA.

From a notebook in this folder:

```python
import sys
from pathlib import Path

import torch

sys.path.insert(0, str(Path("code").resolve()))
from chessformer_encoder import ChessformerEncoder
from classification_head import ClassificationHead

device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
encoder = ChessformerEncoder.from_pretrained().to(device)
head = ClassificationHead().to(device)

# positions: correctly encoded float32 Lc0 planes [B, 112, 8, 8]
# labels: float32 multi-hot concept labels [B, 23]
features = encoder(positions.to(device))       # [B, 64, 256], no gradients
logits = head(features)                       # [B, 23], trainable
loss = torch.nn.BCEWithLogitsLoss()(logits, labels.to(device))
probabilities = logits.sigmoid()
```

`from_pretrained()` downloads the checkpoint only when missing and validates
its SHA-256. It caches it in `data/pretrained/` by default; pass `cache_dir` to
choose another directory. `ChessformerEncoder(checkpoint_path)` loads an
existing file without network access. The MLP is randomly initialized;
set `torch.manual_seed(...)` before creating it for reproducible initialization.

The encoder also accepts equivalent square-major `[B, 64, 112]` input. Neither
class encodes FENs, infers history, flips the board, or defines the 23 concept
names. Supply the selected checkpoint's **classical 112-plane Lc0 encoding**,
including the correct history, side-to-move orientation and feature scaling.
Square embeddings retain that orientation. Keep label ordering consistent in
the notebook. Inputs and modules must be on the same device and use compatible
floating-point dtypes. The encoder stays frozen/eval even inside a parent
`nn.Sequential(encoder, head).train()`.

## Pretrained network and extraction

This uses **Lc0 T1-256x10-distilled-swa-2432500** (10 encoder layers, width 256),
not the original paper's separately trained CF-6M. The official weights are
listed on [Lc0's network page](https://lczero.org/play/networks/bestnets/).
The retained encoder has **19,661,056 learned weights**; the new classification
head has **4,230,423 trainable parameters**. The ONNX converter represents many
frozen weights as registered PyTorch buffers, so `encoder.parameters()` alone
does not count every pretrained weight. Both parameters and buffers move with
`.to(device)` and are included in `state_dict()`.

- Official source: [Lc0 `.pb.gz` checkpoint](https://storage.lczero.org/files/networks-contrib/t1-256x10-distilled-swa-2432500.pb.gz).
- Loaded artifact: [LCZeroLens ONNX export, revision c7b3675](https://huggingface.co/lczerolens/t1-256x10-distilled-swa-2432500/blob/c7b3675/model.onnx).
- ONNX SHA-256: `a5cf50f8d5e08c1f42c9a30bdcbd3a2deeef209f24ca4104d4170eda1b193bad`.
- Official protobuf SHA-256: `bc27a6cae8ad36f2b9a80a6ad9dabb0d6fda25b1e7f481a79bc359e14f563406`.

The constructor extracts the graph from `/input/planes` through
`/encoder9/ln2`, then converts **only that graph** to PyTorch. Input embedding,
positional features, gating, smolgen, all encoder blocks, and normalization
remain intact. Policy, value, and moves-left computations and weights are
absent from the resulting module. The cached original export still contains
the full network. Its flattened `[B * 64, 256]` output is reshaped to
`[B, 64, 256]`; no pooling or extra projection is applied.

This loader deliberately supports one checksum-pinned export rather than
guessing an extraction point for arbitrary checkpoints. To use a different
Lc0 network later, verify its architecture and extraction boundary first.

Pretrained weights retain their upstream terms; the export's repository does
not supply a model license. ONNX is Apache-2.0, onnx2torch is Apache-2.0,
PyTorch and torchvision are BSD-3-Clause. No upstream source code is vendored.

## Validation

Install `requirements-dev.txt`, cache the checkpoint, and run from repo root:

```text
python -m pytest "ML/concept classifier/code/tests" -q
```

Tests compare extracted embeddings against the original export using ONNX
Runtime and verify that a training step changes only the classification head.
Integration tests skip when the pretrained checkpoint is not present; they
never download a model as a side effect of running tests.

Initial CPU validation: all 19 tests passed. Independently, all 255 learned
encoder tensors in the ONNX export were compared with the official protobuf
checkpoint above after decoding its LINEAR16 weights and matching matrix
layouts. The largest absolute weight difference was `4.77e-7`. Embeddings
were checked against the original ONNX graph at batch sizes 1 and 3 with
float32 tolerances `rtol=1e-4`, `atol=5e-5`. CUDA execution has not been tested.
