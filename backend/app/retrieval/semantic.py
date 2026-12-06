"""Offline, pinned MiniLM inference; downloading is an explicit maintenance action.

The upstream quantized ONNX graph supplies token embeddings. Attention-masked
mean pooling and L2 normalization follow its model card. English semantic
matching is a model capability to evaluate, not an authorization mechanism.
"""

import argparse
import hashlib
import importlib.metadata
import json
import subprocess
import tempfile
from pathlib import Path
from threading import Event, Lock, Timer
from typing import Any, cast

import numpy as np
import numpy.typing as npt
import onnxruntime as ort  # type: ignore[import-untyped]
from tokenizers import Tokenizer

ROOT = Path(__file__).resolve().parents[3]
MANIFEST_PATH = ROOT / "data/retrieval/n13-model.json"
MANIFEST: dict[str, Any] = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
DIMENSIONS = 384
MAX_BATCH = 16
MAX_CHARACTERS = 8000
MAX_TOKENS = 256
INFERENCE_TIMEOUT_SECONDS = 5.0
DEFAULT_MODEL_DIRECTORY = ROOT / "qa/models/n13"
MODEL_ID = str(MANIFEST["model_id"])
CONFIG = {
    key: MANIFEST[key]
    for key in (
        "model_id",
        "encoder_version",
        "special_tokens",
        "padding",
        "revision",
        "dimensions",
        "pooling",
        "normalize",
        "max_tokens",
        "overlength",
        "max_batch",
        "max_characters",
        "inference_timeout_seconds",
        "providers",
        "intra_op_threads",
        "inter_op_threads",
        "onnx_optimization",
        "runtime_versions",
    )
}
CONFIG["assets"] = {
    name: {"sha256": value["sha256"], "bytes": value["bytes"]}
    for name, value in MANIFEST["assets"].items()
}
CONFIG_SHA256 = hashlib.sha256(
    json.dumps(CONFIG, sort_keys=True, separators=(",", ":")).encode()
).hexdigest()


class SemanticUnavailable(Exception):
    """Bounded semantic inference cannot return a verified embedding."""


class SemanticTimeout(SemanticUnavailable):
    """The local inference deadline elapsed before a result was available."""


def _read_asset(directory: Path, name: str) -> bytes:
    """Read once; the verified bytes are the bytes passed to native parsers."""
    asset = MANIFEST["assets"][name]
    path = directory / name
    try:
        if directory.is_symlink() or path.is_symlink() or not path.is_file():
            raise SemanticUnavailable("Semantic model assets are unavailable")
        if path.stat().st_size != asset["bytes"]:
            raise SemanticUnavailable("Semantic model asset size mismatch")
        with path.open("rb") as stream:
            content = stream.read(int(asset["bytes"]) + 1)
    except OSError as exc:
        raise SemanticUnavailable("Semantic model assets are unavailable") from exc
    if (
        len(content) != asset["bytes"]
        or hashlib.sha256(content).hexdigest() != asset["sha256"]
    ):
        raise SemanticUnavailable("Semantic model asset digest mismatch")
    return content


def mean_pool(
    tokens: npt.NDArray[np.float32], mask: npt.NDArray[np.int64]
) -> list[list[float]]:
    """Validate shape/numbers and pool only the non-padding token positions."""
    if (
        tokens.ndim != 3
        or mask.ndim != 2
        or tokens.shape[:2] != mask.shape
        or tokens.shape[2] != DIMENSIONS
        or not 1 <= tokens.shape[0] <= MAX_BATCH
        or not 1 <= tokens.shape[1] <= MAX_TOKENS
        or not np.isfinite(tokens).all()
        or not np.isin(mask, [0, 1]).all()
    ):
        raise SemanticUnavailable("Invalid semantic model output")
    weights = mask.astype(np.float32)[..., np.newaxis]
    counts = weights.sum(axis=1)
    if (counts <= 0).any():
        raise SemanticUnavailable("Semantic model returned an empty token mask")
    pooled = (tokens * weights).sum(axis=1) / counts
    norms = np.linalg.norm(pooled, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or (norms <= 1e-12).any():
        raise SemanticUnavailable("Semantic model returned an invalid vector norm")
    normalized = pooled / norms
    if not np.isfinite(normalized).all():
        raise SemanticUnavailable("Semantic model returned non-finite embeddings")
    return cast(list[list[float]], normalized.tolist())


class SemanticEncoder:
    """Verify assets at construction; use no hub client, remote code or network."""

    def __init__(self, model_directory: Path) -> None:
        for package, expected in MANIFEST["runtime_versions"].items():
            if importlib.metadata.version(package) != expected:
                raise SemanticUnavailable("Semantic runtime version mismatch")
        if (
            CONFIG["dimensions"] != DIMENSIONS
            or CONFIG["max_tokens"] != MAX_TOKENS
            or CONFIG["max_batch"] != MAX_BATCH
            or CONFIG["max_characters"] != MAX_CHARACTERS
            or CONFIG["inference_timeout_seconds"] != INFERENCE_TIMEOUT_SECONDS
        ):
            raise SemanticUnavailable("Semantic manifest and runtime disagree")
        model = _read_asset(model_directory, "model.onnx")
        tokenizer = _read_asset(model_directory, "tokenizer.json")
        try:
            self._tokenizer = Tokenizer.from_str(tokenizer.decode("utf-8"))
            self._tokenizer.no_truncation()
            self._tokenizer.enable_padding(
                direction="right", pad_id=0, pad_type_id=0, pad_token="[PAD]"
            )
            options = ort.SessionOptions()
            options.intra_op_num_threads = 1
            options.inter_op_num_threads = 1
            options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            options.graph_optimization_level = (
                ort.GraphOptimizationLevel.ORT_DISABLE_ALL
            )
            options.enable_profiling = False
            options.log_severity_level = 3
            ort.disable_telemetry_events()
            self._session = ort.InferenceSession(
                model, sess_options=options, providers=["CPUExecutionProvider"]
            )
            inputs = {item.name for item in self._session.get_inputs()}
            outputs = {item.name for item in self._session.get_outputs()}
            if inputs != {"input_ids", "attention_mask", "token_type_ids"} or (
                "last_hidden_state" not in outputs
            ):
                raise SemanticUnavailable("Semantic model contract mismatch")
        except SemanticUnavailable:
            raise
        except Exception as exc:
            raise SemanticUnavailable("Semantic model could not be loaded") from exc
        self._lock = Lock()

    def encode(self, texts: list[str]) -> list[list[float]]:
        if not isinstance(texts, list) or len(texts) > MAX_BATCH:
            raise ValueError("Semantic batch exceeds the permitted size")
        if not texts:
            return []
        if any(
            not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARACTERS
            for text in texts
        ):
            raise ValueError("Semantic input must be bounded nonempty text")
        if not self._lock.acquire(timeout=1.0):
            raise SemanticUnavailable("Semantic encoder is busy")
        try:
            encoded = self._tokenizer.encode_batch(texts, add_special_tokens=True)
            if any(len(item.ids) > MAX_TOKENS for item in encoded):
                raise ValueError("Semantic input exceeds the 256-token limit")
            inputs = {
                "input_ids": np.asarray([item.ids for item in encoded], dtype=np.int64),
                "attention_mask": np.asarray(
                    [item.attention_mask for item in encoded], dtype=np.int64
                ),
                "token_type_ids": np.asarray(
                    [item.type_ids for item in encoded], dtype=np.int64
                ),
            }
            run_options = ort.RunOptions()
            expired = Event()

            def terminate() -> None:
                expired.set()
                run_options.terminate = True

            timer = Timer(INFERENCE_TIMEOUT_SECONDS, terminate)
            timer.daemon = True
            timer.start()
            try:
                output = self._session.run(
                    ["last_hidden_state"], inputs, run_options=run_options
                )[0]
                if expired.is_set():
                    raise SemanticTimeout("Semantic inference deadline exceeded")
            except SemanticTimeout:
                raise
            except Exception as exc:
                if expired.is_set():
                    raise SemanticTimeout(
                        "Semantic inference deadline exceeded"
                    ) from exc
                raise SemanticUnavailable(
                    "Semantic inference did not complete"
                ) from exc
            finally:
                timer.cancel()
            return mean_pool(
                np.asarray(output, dtype=np.float32), inputs["attention_mask"]
            )
        finally:
            self._lock.release()


def download_assets(directory: Path = DEFAULT_MODEL_DIRECTORY) -> None:
    """Explicit CLI maintenance only; HTTPS downloads have byte/time/hash limits."""
    if (
        directory.resolve() != DEFAULT_MODEL_DIRECTORY.resolve()
        or directory.is_symlink()
    ):
        raise ValueError("Downloads are restricted to the project model directory")
    directory.mkdir(parents=True, exist_ok=True)
    for name, asset in MANIFEST["assets"].items():
        destination = directory / name
        if destination.exists() or destination.is_symlink():
            _read_asset(directory, name)
            continue
        expected_prefix = (
            "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/"
            + str(MANIFEST["revision"])
            + "/"
        )
        if not str(asset["url"]).startswith(expected_prefix):
            raise ValueError("Unexpected semantic asset source")
        # A redirect body may exceed a tiny configuration file's length. The
        # transport floor is bounded; exact final length/hash are still required.
        with tempfile.TemporaryDirectory(prefix=".download-", dir=directory) as temp:
            staged = Path(temp) / name
            try:
                subprocess.run(
                    [
                        "curl",
                        "--fail",
                        "--silent",
                        "--show-error",
                        "--location",
                        "--proto",
                        "=https",
                        "--proto-redir",
                        "=https",
                        "--connect-timeout",
                        "10",
                        "--max-time",
                        "120",
                        "--max-filesize",
                        str(max(int(asset["bytes"]), 65536)),
                        "--output",
                        str(staged),
                        "--",
                        str(asset["url"]),
                    ],
                    check=True,
                    capture_output=True,
                    timeout=125,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise SemanticUnavailable("Semantic asset download failed") from exc
            _read_asset(Path(temp), name)
            # Do not overwrite an independently created asset after download.
            try:
                destination.hardlink_to(staged)
            except FileExistsError:
                _read_asset(directory, name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if not args.download and not args.verify:
        parser.error("Choose --download or --verify explicitly")
    if args.download:
        download_assets()
    encoder = SemanticEncoder(DEFAULT_MODEL_DIRECTORY)
    vectors = encoder.encode(["An order needs a delivery follow-up."])
    print(
        json.dumps(
            {
                "model_id": MODEL_ID,
                "dimensions": len(vectors[0]),
                "config_sha256": CONFIG_SHA256,
                "runtime": "offline-cpu",
            }
        )
    )


if __name__ == "__main__":
    main()
