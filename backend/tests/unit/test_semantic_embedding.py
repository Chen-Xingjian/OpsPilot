"""Semantic bounds and pooling oracles; real-model evidence is a separate lab."""

import hashlib
import importlib.metadata
import subprocess
import time
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from app.retrieval import semantic as s


def test_masked_mean_and_unit_norm_have_independent_numeric_oracle() -> None:
    tokens = np.zeros((1, 3, 384), dtype=np.float32)
    tokens[0, 0, :2] = [2, 0]
    tokens[0, 1, :2] = [0, 2]
    tokens[0, 2, :2] = [100, 200]  # Padding must not alter the direction.
    vector = s.mean_pool(tokens, np.asarray([[1, 1, 0]], dtype=np.int64))[0]
    assert vector[:2] == pytest.approx([2**-0.5, 2**-0.5])
    assert vector[2:] == [0] * 382
    assert sum(x * x for x in vector) == pytest.approx(1)


@pytest.mark.parametrize("fault", ["nan", "zero", "dimension", "mask", "no_tokens"])
def test_invalid_model_output_never_becomes_an_embedding(fault: str) -> None:
    tokens = np.ones((1, 2, 384), dtype=np.float32)
    mask = np.ones((1, 2), dtype=np.int64)
    if fault == "nan":
        tokens[0, 0, 0] = np.nan
    elif fault == "zero":
        tokens[:] = 0
    elif fault == "dimension":
        tokens = tokens[:, :, :383]
    elif fault == "mask":
        mask[0, 0] = 2
    else:
        mask[:] = 0
    with pytest.raises(s.SemanticUnavailable):
        s.mean_pool(tokens, mask)


def test_missing_corrupt_and_symlink_assets_fail_before_native_loading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = b"original"
    asset = {"bytes": len(original), "sha256": hashlib.sha256(original).hexdigest()}
    monkeypatch.setattr(s, "MANIFEST", {"assets": {"model.onnx": asset}})
    with pytest.raises(s.SemanticUnavailable):
        s._read_asset(tmp_path, "model.onnx")
    path = tmp_path / "model.onnx"
    path.write_bytes(original)
    assert s._read_asset(tmp_path, "model.onnx") == original
    path.write_bytes(b"tampered")  # Same size; a length-only check is insufficient.
    with pytest.raises(s.SemanticUnavailable, match="digest"):
        s._read_asset(tmp_path, "model.onnx")
    path.unlink()
    target = tmp_path / "target"
    target.write_bytes(original)
    path.symlink_to(target)
    with pytest.raises(s.SemanticUnavailable):
        s._read_asset(tmp_path, "model.onnx")


def test_runtime_version_mismatch_fails_before_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(importlib.metadata, "version", lambda _: "different")
    with pytest.raises(s.SemanticUnavailable, match="version mismatch"):
        s.SemanticEncoder(tmp_path)


class _Tokenizer:
    def __init__(self, length: int = 2) -> None:
        self.length = length

    def encode_batch(self, texts: list[str], **_: Any) -> list[SimpleNamespace]:
        return [
            SimpleNamespace(
                ids=[1] * self.length,
                attention_mask=[1] * self.length,
                type_ids=[0] * self.length,
            )
            for _ in texts
        ]


class _Session:
    calls = 0
    delay = False
    raise_after_deadline = True
    failure: Exception | None = None

    def run(self, _: Any, inputs: Any, *, run_options: Any) -> list[Any]:
        self.calls += 1
        if self.delay:
            # Observe the actual timer's native RunOptions signal without
            # relying on an exact scheduler delay or loading a model asset.
            wait_until = time.monotonic() + 1.0
            while not run_options.terminate and time.monotonic() < wait_until:
                time.sleep(0.001)
            assert run_options.terminate
            if self.raise_after_deadline:
                raise RuntimeError("terminated by the deadline")
        if self.failure is not None:
            raise self.failure
        shape = (*inputs["input_ids"].shape, 384)
        return [np.ones(shape, dtype=np.float32)]


def _encoder(length: int = 2) -> tuple[s.SemanticEncoder, _Session]:
    encoder = s.SemanticEncoder.__new__(s.SemanticEncoder)
    cast(Any, encoder)._tokenizer = _Tokenizer(length)
    session = _Session()
    encoder._session = session
    encoder._lock = Lock()
    return encoder, session


@pytest.mark.parametrize("texts", [[""], [" "], ["x" * 8001], ["x"] * 17])
def test_invalid_inputs_never_call_model(texts: list[str]) -> None:
    encoder, session = _encoder()
    with pytest.raises(ValueError):
        encoder.encode(texts)
    assert session.calls == 0


def test_long_token_sequence_is_rejected_without_silent_truncation() -> None:
    encoder, session = _encoder(257)
    with pytest.raises(ValueError, match="256-token"):
        encoder.encode(["synthetic query"])
    assert session.calls == 0


def test_busy_encoder_fails_without_parallel_native_calls() -> None:
    encoder, session = _encoder()
    encoder._lock.acquire()
    try:
        with pytest.raises(s.SemanticUnavailable, match="busy"):
            encoder.encode(["query"])
    finally:
        encoder._lock.release()
    assert session.calls == 0


@pytest.mark.parametrize("native_raises", [True, False])
def test_timeout_releases_lock_and_does_not_poison_next_run(
    monkeypatch: pytest.MonkeyPatch, native_raises: bool
) -> None:
    encoder, session = _encoder()
    monkeypatch.setattr(s, "INFERENCE_TIMEOUT_SECONDS", 0.005)
    session.delay = True
    session.raise_after_deadline = native_raises
    with pytest.raises(s.SemanticTimeout, match="deadline exceeded") as caught:
        encoder.encode(["query"])
    assert isinstance(caught.value, s.SemanticUnavailable)
    if native_raises:
        assert isinstance(caught.value.__cause__, RuntimeError)
    else:
        assert caught.value.__cause__ is None
    session.delay = False
    result = encoder.encode(["next query"])
    assert len(result) == 1 and len(result[0]) == 384
    assert session.calls == 2


def test_generic_native_error_is_not_mislabeled_as_a_timeout() -> None:
    encoder, session = _encoder()
    failure = RuntimeError("A native error message may mention timeout")
    session.failure = failure
    with pytest.raises(s.SemanticUnavailable, match="did not complete") as caught:
        encoder.encode(["query"])
    assert type(caught.value) is s.SemanticUnavailable
    assert caught.value.__cause__ is failure
    session.failure = None
    assert len(encoder.encode(["next query"])[0]) == 384


def test_explicit_semantic_timeout_is_preserved_by_native_wrapper() -> None:
    encoder, session = _encoder()
    failure = s.SemanticTimeout("Semantic inference deadline exceeded")
    session.failure = failure
    with pytest.raises(s.SemanticTimeout) as caught:
        encoder.encode(["query"])
    assert caught.value is failure
    assert caught.value.__cause__ is None


def test_empty_batch_does_not_invoke_model() -> None:
    encoder, session = _encoder()
    assert encoder.encode([]) == []
    assert session.calls == 0


def test_downloader_refuses_an_unrelated_destination(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="restricted"):
        s.download_assets(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_download_validates_bytes_and_reuses_only_matching_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = b"model asset"
    directory = tmp_path / "n13"
    revision = "a" * 40
    manifest = {
        "revision": revision,
        "assets": {
            "model.onnx": {
                "bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
                "url": "https://huggingface.co/sentence-transformers/"
                "all-MiniLM-L6-v2/resolve/" + revision + "/onnx/model.onnx",
            }
        },
    }
    monkeypatch.setattr(s, "DEFAULT_MODEL_DIRECTORY", directory)
    monkeypatch.setattr(s, "MANIFEST", manifest)
    calls: list[list[str]] = []

    def download(command: list[str], **options: Any) -> None:
        calls.append(command)
        assert options["timeout"] == 125
        assert command[command.index("--proto") + 1] == "=https"
        Path(command[command.index("--output") + 1]).write_bytes(content)

    monkeypatch.setattr(subprocess, "run", download)
    s.download_assets(directory)
    assert (directory / "model.onnx").read_bytes() == content
    s.download_assets(directory)
    assert len(calls) == 1
    (directory / "model.onnx").write_bytes(b"bad content")
    with pytest.raises(s.SemanticUnavailable):
        s.download_assets(directory)
    assert len(calls) == 1
