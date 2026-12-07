"""Resumable downloads from the official DeepMind ChessBench bucket."""
import base64
import hashlib
import json
from pathlib import Path
import urllib.request

from .jobs import atomic_json, progress

BASE_URL = "https://storage.googleapis.com/searchless_chess/data"


def chessbench_url(split="test", dataset="state_value", shard=0):
    if split not in {"test", "train"} or dataset not in {"state_value", "behavioral_cloning", "action_value"}:
        raise ValueError("Unsupported ChessBench split or dataset")
    if not 0 <= shard < 2148:
        raise ValueError("Action-value shard must be between 0 and 2147")
    name = f"{dataset}_data.bag"
    if split == "train" and dataset == "action_value":
        name = f"action_value-{shard:05d}-of-02148_data.bag"
    return f"{BASE_URL}/{split}/{name}"


def md5_file(path):
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return base64.b64encode(digest.digest()).decode()


def download_chessbench(destination: Path, *, split="test", dataset="state_value", shard=0):
    url = chessbench_url(split, dataset, shard)
    target = destination / split / url.rsplit("/", 1)[1]
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as response:
        size = int(response.headers["Content-Length"])
        etag = response.headers.get("ETag")
        hashes = ",".join(response.headers.get_all("x-goog-hash", []))
        expected_md5 = next((part.strip()[4:] for part in hashes.split(",") if part.strip().startswith("md5=")), None)
    if not etag or not expected_md5:
        raise ValueError("Official source did not supply an ETag and MD5 checksum")
    metadata = {"url": url, "bytes": size, "etag": etag, "md5": expected_md5}
    if target.exists():
        if target.stat().st_size == size and md5_file(target) == expected_md5:
            return {**metadata, "path": str(target), "cached": True}
        raise ValueError(f"Existing file does not match the official checksum: {target}")
    partial = target.with_suffix(target.suffix + ".part")
    receipt = partial.with_suffix(partial.suffix + ".json")
    saved = json.loads(receipt.read_text()) if receipt.exists() else None
    if partial.exists() and saved != metadata:
        raise ValueError(f"Partial download has different source metadata: {partial}")
    atomic_json(receipt, metadata)
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > size:
        raise ValueError("Partial download exceeds the source size")
    if offset < size:
        headers = {"Range": f"bytes={offset}-", "If-Range": etag} if offset else {}
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=60) as response:
            if offset and (response.status != 206 or not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-")):
                raise ValueError("Source did not honor the requested download range")
            if response.headers.get("ETag") != etag:
                raise ValueError("Source changed during download; partial file retained")
            with partial.open("ab" if offset else "wb") as output:
                reported = offset
                while chunk := response.read(4 * 1024 * 1024):
                    output.write(chunk)
                    offset += len(chunk)
                    if offset - reported >= 64 * 1024 * 1024:
                        progress(job="download", downloaded=offset, total=size)
                        reported = offset
    if partial.stat().st_size != size or md5_file(partial) != expected_md5:
        raise ValueError("Downloaded file failed size/checksum validation; partial file retained")
    partial.replace(target)
    atomic_json(target.with_suffix(target.suffix + ".source.json"), metadata)
    receipt.unlink(missing_ok=True)
    return {**metadata, "path": str(target), "cached": False}
