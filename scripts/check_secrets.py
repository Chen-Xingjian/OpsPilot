"""Fail on detector errors or findings in tracked and untracked publishable files."""

import ast
import base64
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Any, TypeGuard

type Candidates = dict[tuple[int, str], str]


def source_digest_candidates(root: Path, name: str) -> Candidates:
    """Rehash individually named public pins; never ignore a file or detector."""
    pins = {
        "backend/app/retrieval/config.py": (
            ("SOURCE_MANIFEST_SHA256", "data/processed/n05/manifest.json"),
        ),
        "backend/app/retrieval/lab.py": (
            ("FIXTURE_SHA256", "data/retrieval/n10-dev-v1.json"),
        ),
        "tests/data/test_n10_corpus.py": (
            ("FIXTURE_SHA256", "data/retrieval/n10-dev-v1.json"),
        ),
        "backend/app/retrieval/hybrid_lab.py": (
            ("FIXTURE_SHA256", "evals/retrieval/n13-dev-v1.json"),
        ),
        "tests/data/n17_oracle.py": (
            ("ORDERS_SHA256", "data/processed/n05/orders.jsonl"),
            ("MANIFEST_SHA256", "data/processed/n05/manifest.json"),
        ),
    }
    migration = name == "backend/migrations/versions/0009_operational_metrics.py"
    if name not in pins and not migration:
        return {}
    source = (root / name).read_text(encoding="utf-8")
    parsed = ast.parse(source)
    literals = [
        node.value.decode("latin-1") if isinstance(node.value, bytes) else node.value
        for node in ast.walk(parsed)
        if isinstance(node, ast.Constant) and isinstance(node.value, str | bytes)
    ]

    def verified(target: str) -> str | None:
        file = root / target
        if (
            file.is_symlink()
            or not file.is_file()
            or file.resolve() != root.resolve() / target
        ):
            return None
        actual = hashlib.sha256(file.read_bytes()).hexdigest()
        # Include decoded text and bytes literals. Latin-1 preserves every byte,
        # including any embedded ASCII digest; escaped/concatenated duplicate
        # uses cannot exploit the entropy detector's per-file deduplication.
        if (
            source.count(actual) != 1
            or sum(value.count(actual) for value in literals) != 1
        ):
            return None
        return actual

    output: Candidates = {}
    for variable, target in pins.get(name, ()):
        actual = verified(target)
        assignments = [
            node
            for node in ast.walk(parsed)
            if isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Store)
            and node.id == variable
        ]
        if actual is None or len(assignments) != 1:
            continue
        for node in parsed.body:
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == variable
                and isinstance(node.value, ast.Constant)
                and node.value.value == actual
                and ast.get_source_segment(source, node.value)
                in {f'"{actual}"', f"'{actual}'"}
            ):
                output[
                    (node.value.lineno, hashlib.sha1(actual.encode()).hexdigest())
                ] = "verified_public_source_sha256"
    if not migration:
        return output
    actual = verified("data/processed/n05/manifest.json")
    upgrades = [
        node
        for node in parsed.body
        if isinstance(node, ast.FunctionDef) and node.name == "upgrade"
    ]
    if actual is None or len(upgrades) != 1 or len(upgrades[0].body) != 1:
        return output
    statement = upgrades[0].body[0]
    if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
        return output
    call = statement.value
    if (
        not isinstance(call.func, ast.Attribute)
        or not isinstance(call.func.value, ast.Name)
        or call.func.value.id != "op"
        or call.func.attr != "execute"
        or len(call.args) != 1
        or call.keywords
        or not isinstance(call.args[0], ast.Constant)
        or not isinstance(call.args[0].value, str)
    ):
        return output
    sql_node = call.args[0]
    sql = sql_node.value
    assert isinstance(sql, str)
    segment = ast.get_source_segment(source, sql_node)
    quoted = list(re.finditer(r"'(?:[^']|'')*'", sql))
    adjacent = any(
        re.fullmatch(r"\s*(?:\|\|\s*)?", sql[left.end() : right.start()])
        for left, right in zip(quoted, quoted[1:], strict=False)
    )
    # This one migration uses one raw SQL literal. Do not infer arbitrary SQL
    # expressions, escaped constants or adjacent/concatenated SQL literals.
    if (
        segment is None
        or not segment.startswith('r"""')
        or not segment.endswith('"""')
        or segment[4:-3] != sql
        or "\\" in sql.replace(r"E'\n'", "")
        or re.search(r"(?i)\b(?:[EBX]|U&)\s*'", sql.replace(r"E'\n'", ""))
        or adjacent
    ):
        return output
    comparison = re.search(
        rf"(?m)^\s+OR fi\.manifest_sha256<>\s*'({actual})'\),false\),$", sql
    )
    if comparison is not None:
        line = sql_node.lineno + sql[: comparison.start(1)].count("\n")
        output[(line, hashlib.sha1(actual.encode()).hexdigest())] = (
            "verified_public_source_sha256"
        )
    return output


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Ambiguous duplicate JSON keys")
    return result


def evidence_json(name: str) -> bool:
    return re.fullmatch(r"docs/evidence/N[0-9]{2}/.+\.json", name) is not None


def json_properties(text: str) -> list[tuple[int, str, str, str]]:
    properties = []
    for number, line in enumerate(text.splitlines(), 1):
        match = re.fullmatch(
            r'\s*("(?:[^"\\]|\\.)*")\s*:\s*("(?:[^"\\]|\\.)*")\s*,?\s*', line
        )
        if match is not None:
            key, value = (json.loads(part) for part in match.groups())
            properties.append((number, key, value, match[2][1:-1]))
    return properties


def json_strings(value: object) -> list[str]:
    """Include keys and unknown fields when checking for ambiguous reuse."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [
            part for key, item in value.items() for part in [key, *json_strings(item)]
        ]
    if isinstance(value, list):
        return [part for item in value for part in json_strings(item)]
    return []


def npm_integrities(content: str) -> Counter[str]:
    """Classify declared npm SRI digests; do not claim to verify tarball bytes."""
    lock = json.loads(content, object_pairs_hook=unique_object)
    if not isinstance(lock, dict) or lock.get("lockfileVersion") != 3:
        return Counter()
    packages = lock.get("packages")
    if not isinstance(packages, dict):
        return Counter()
    allowed: Counter[str] = Counter()
    package = r"(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*"
    for path, entry in packages.items():
        match = re.fullmatch(
            rf"(?:node_modules/{package}/)*node_modules/({package})", path
        )
        if match is None or not isinstance(entry, dict):
            continue
        name = match[1]
        version = entry.get("version")
        if not isinstance(version, str) or not re.fullmatch(
            r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?", version
        ):
            continue
        expected = (
            f"https://registry.npmjs.org/{name}/-/{name.split('/')[-1]}-{version}.tgz"
        )
        sri = entry.get("integrity")
        if entry.get("resolved") != expected or not isinstance(sri, str):
            continue
        if not re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", sri):
            continue
        decoded = base64.b64decode(sri[7:], validate=True)
        if len(decoded) == 64 and base64.b64encode(decoded).decode() == sri[7:]:
            allowed[sri] += 1
    # Count decoded keys and values too: an unknown occurrence may use Unicode
    # escapes that defeat a literal-content count or an entropy detector.
    strings = json_strings(lock)
    return Counter(
        {
            sri: count
            for sri, count in allowed.items()
            if sum(part.count(sri) for part in strings) == count
        }
    )


def embedded_npm_candidates(
    root: Path, name: str
) -> tuple[Candidates, list[tuple[str, str, Candidates]]]:
    """Keep wrapper scanning and additionally scan SHA-verified decoded locks.

    A neutral filename avoids detect-secrets' whole-lockfile exclusion. Only
    canonical SHA-512 SRI properties in npm v3 package entries qualify; reuse
    anywhere else, duplicate keys or noncanonical escaping remains fail-closed.
    """
    if not evidence_json(name):
        return {}, []
    text = (root / name).read_text(encoding="utf-8")
    try:
        document = json.loads(text, object_pairs_hook=unique_object)
    except ValueError:
        return {}, []
    if not isinstance(document, dict) or not isinstance(document.get("files"), dict):
        return {}, []
    snapshots = []
    all_allowed: Counter[str] = Counter()
    for path, entry in document["files"].items():
        if (
            PurePosixPath(path).name != "package-lock.json"
            or PurePosixPath(path).is_absolute()
            or ".." in PurePosixPath(path).parts
            or not isinstance(entry, dict)
            or not isinstance(entry.get("content"), str)
        ):
            continue
        content = entry["content"]
        if entry.get("sha256") != hashlib.sha256(content.encode()).hexdigest():
            raise RuntimeError("Embedded lock snapshot does not match its content SHA")
        allowed = npm_integrities(content)
        all_allowed.update(allowed)
        snapshots.append((path, content, allowed))
    wrapper_strings = json_strings(document)
    unambiguous = {
        value
        for value, count in all_allowed.items()
        if sum(part.count(value) for part in wrapper_strings) == count
    }
    raw: Candidates = {}
    decoded_jobs = []
    properties = json_properties(text)
    reason = "declared_npm_sha512_integrity"
    for path, content, allowed in snapshots:
        safe = {
            value
            for value, count in allowed.items()
            if value in unambiguous and content.count(value) == count
        }
        for number, key, value, _ in properties:
            if key == "content" and value == content:
                for sri in safe:
                    # Escaped JSON quotes leave one backslash in this detector's
                    # candidate. No other detector type receives the exception.
                    raw[(number, hashlib.sha1((sri + "\\").encode()).hexdigest())] = (
                        reason
                    )
        decoded: Candidates = {}
        for number, key, value, lexical in json_properties(content):
            if key == "integrity" and value in safe and lexical == value:
                decoded[(number, hashlib.sha1(value.encode()).hexdigest())] = reason
        decoded_jobs.append((path, content, decoded))
    return raw, decoded_jobs


def metadata_candidates(root: Path, name: str) -> Candidates:
    """Recognize individual provenance values, never exclude a file or detector.

    Historical hash-only records cannot be rehashed from today's working tree.
    Their exception is limited to existing file-hash JSON schemas. Embedded
    snapshots must actually match their content hash. Integrity validation is a
    separate check; a declared historical digest is not called verified here.
    """
    if name != "PACKAGE_MANIFEST.json" and not evidence_json(name):
        return {}

    try:
        text = (root / name).read_text(encoding="utf-8")
        document = json.loads(text, object_pairs_hook=unique_object)
    except (OSError, UnicodeError, ValueError):
        return {}
    if not isinstance(document, dict):
        return {}

    allowed: dict[tuple[str, str], Counter[str]] = {}

    def file_path(value: object) -> TypeGuard[str]:
        return (
            isinstance(value, str)
            and bool(value)
            and ".." not in PurePosixPath(value).parts
            and not any(character in value for character in "\n\r\0\\")
        )

    def digest(key: str, value: object, reason: str = "declared_file_sha256") -> None:
        if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value):
            allowed.setdefault((key, value), Counter())[reason] += 1

    def file_map(value: object) -> None:
        if isinstance(value, dict):
            for path, item in value.items():
                if not file_path(path):
                    continue
                if isinstance(item, str):
                    digest(path, item)
                elif isinstance(item, dict) and isinstance(item.get("content"), str):
                    actual = hashlib.sha256(item["content"].encode()).hexdigest()
                    if item.get("sha256") == actual:
                        digest("sha256", actual, "verified_embedded_content_sha256")

    files = document.get("files")
    file_map(files)
    if isinstance(files, list):
        for item in files:
            if isinstance(item, dict) and file_path(item.get("path")):
                digest("sha256", item.get("sha256"))
    payload = document.get("payload")
    if isinstance(payload, dict):
        file_map(payload.get("files"))
    records = document.get("records")
    if isinstance(records, list):
        for item in records:
            if isinstance(item, dict):
                for field in ("source", "translation"):
                    if file_path(item.get(field)):
                        digest(f"{field}_sha256", item.get(f"{field}_sha256"))
    guide = document.get("review_guide")
    if isinstance(guide, dict) and file_path(guide.get("file")):
        digest("sha256", guide.get("sha256"))
        file_map(guide.get("source_sha256"))

    project_path = document.get("project_root")
    if (
        name.endswith("/environment.json")
        and re.fullmatch(r"N[0-9]{2}", str(document.get("node_id", "")))
        and file_path(project_path)
        and PurePosixPath(project_path).is_absolute()
    ):
        allowed[("project_root", project_path)] = Counter(
            {"declared_environment_project_path": 1}
        )

    observed: Counter[tuple[str, str]] = Counter()

    def count_properties(value: object) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if isinstance(item, str):
                    observed[(key, item)] += 1
                count_properties(item)
        elif isinstance(value, list):
            for item in value:
                count_properties(item)

    count_properties(document)
    output = {}
    for number, key, value, lexical_value in json_properties(text):
        reasons = allowed.get((key, value), Counter())
        # The detector may deduplicate identical values before reporting lines.
        # Conservatively keep all findings if any matching property occurrence
        # lacks schema authorization, or its classification would be ambiguous.
        if len(reasons) != 1 or reasons.total() != observed[(key, value)]:
            continue
        reason = next(iter(reasons))
        # Escaped Unicode paths use a lexical rather than decoded candidate.
        for candidate in (value, lexical_value):
            fingerprint = hashlib.sha1(candidate.encode()).hexdigest()
            output[(number, fingerprint)] = reason
    return output


SEMANTIC_CONFIG_FIELDS = (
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
SEMANTIC_ASSETS = {
    "model.onnx": "onnx/model_qint8_arm64.onnx",
    "tokenizer.json": "tokenizer.json",
    "model-card.md": "README.md",
    "model-config.json": "config.json",
    "pooling-config.json": "1_Pooling/config.json",
    "sentence-config.json": "sentence_bert_config.json",
}


def semantic_manifest(root: Path) -> tuple[str, dict[str, Any]] | None:
    """Validate one explicit public model-metadata schema, without network access.

    This establishes declared source/digest semantics, not the model's actual
    downloaded bytes. The runtime's byte verification is a separate control.
    Unknown keys, unsafe paths, duplicate keys and noncanonical sources fail.
    """
    target = "data/retrieval/n13-model.json"
    path = root / target
    if (
        path.is_symlink()
        or not path.is_file()
        or path.resolve() != root.resolve() / target
    ):
        return None
    try:
        content = path.read_text(encoding="utf-8")
        value = json.loads(content, object_pairs_hook=unique_object)
    except (OSError, UnicodeError, ValueError):
        return None
    keys = set(SEMANTIC_CONFIG_FIELDS) | {
        "schema_version",
        "model_repository",
        "license",
        "model_card_url",
        "language_scope",
        "assets",
        "source_check",
        "reviewed_at",
    }
    if not isinstance(value, dict) or set(value) != keys:
        return None
    revision = value.get("revision")
    repository = "sentence-transformers/all-MiniLM-L6-v2"
    if (
        not isinstance(revision, str)
        or not re.fullmatch(r"[0-9a-f]{40}", revision)
        or value["schema_version"] != 1
        or type(value["schema_version"]) is not int
        or value["model_repository"] != repository
        or value["model_id"] != f"{repository}@{revision}:onnx-qint8-arm64"
        or value["model_card_url"]
        != f"https://huggingface.co/{repository}/blob/{revision}/README.md"
    ):
        return None
    fixed = {
        "dimensions": 384,
        "pooling": "attention-mask-weighted-mean",
        "normalize": "L2",
        "max_tokens": 256,
        "overlength": "reject; no silent truncation",
        "max_batch": 16,
        "max_characters": 8000,
        "inference_timeout_seconds": 5.0,
        "providers": ["CPUExecutionProvider"],
        "intra_op_threads": 1,
        "inter_op_threads": 1,
        "onnx_optimization": "ORT_DISABLE_ALL",
        "encoder_version": "minilm-mask-mean-v1",
        "special_tokens": True,
        "padding": "right-to-longest-with-pad-id-zero",
        "license": "Apache-2.0 (declared in upstream model card)",
        "language_scope": "English; no multilingual quality claim",
    }
    if any(
        value[key] != expected or type(value[key]) is not type(expected)
        for key, expected in fixed.items()
    ):
        return None
    if (
        not isinstance(value["source_check"], str)
        or not isinstance(value["reviewed_at"], str)
        or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value["reviewed_at"])
    ):
        return None
    versions = value["runtime_versions"]
    if (
        not isinstance(versions, dict)
        or set(versions) != {"numpy", "onnxruntime", "tokenizers"}
        or any(
            not isinstance(version, str)
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
            for version in versions.values()
        )
    ):
        return None
    assets = value["assets"]
    if not isinstance(assets, dict) or set(assets) != set(SEMANTIC_ASSETS):
        return None
    for name, source in SEMANTIC_ASSETS.items():
        asset = assets[name]
        if (
            not isinstance(asset, dict)
            or set(asset) != {"source_path", "url", "bytes", "sha256"}
            or asset["source_path"] != source
            or asset["url"]
            != f"https://huggingface.co/{repository}/resolve/{revision}/{source}"
            or type(asset["bytes"]) is not int
            or not 0 < asset["bytes"] <= 100_000_000
            or not isinstance(asset["sha256"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", asset["sha256"])
        ):
            return None
    return content, value


def semantic_metadata_candidates(root: Path, name: str) -> Candidates:
    """Classify only canonical pinned-model revision/digest JSON properties."""
    if name != "data/retrieval/n13-model.json":
        return {}
    parsed = semantic_manifest(root)
    if parsed is None:
        return {}
    content, value = parsed
    strings = json_strings(value)
    revision = value["revision"]
    expected_revision_uses = 3 + len(SEMANTIC_ASSETS)
    candidates: Candidates = {}
    digests = [asset["sha256"] for asset in value["assets"].values()]
    for number, key, item, lexical in json_properties(content):
        if lexical != item:
            continue
        if (
            key == "revision"
            and item == revision
            and content.count(revision) == expected_revision_uses
            and sum(part.count(revision) for part in strings) == expected_revision_uses
        ):
            candidates[(number, hashlib.sha1(item.encode()).hexdigest())] = (
                "declared_upstream_model_revision"
            )
        if (
            key == "sha256"
            and item in digests
            and digests.count(item) == 1
            and content.count(item) == 1
            and sum(part.count(item) for part in strings) == 1
        ):
            candidates[(number, hashlib.sha1(item.encode()).hexdigest())] = (
                "declared_upstream_model_asset_sha256"
            )
    return candidates


def semantic_config_candidates(root: Path, name: str) -> Candidates:
    """Recompute the exact current and documented prior semantic projections."""
    if name != "backend/app/retrieval/hybrid_lab.py":
        return {}
    manifest = semantic_manifest(root)
    if manifest is None:
        return {}
    _, value = manifest
    config = {key: value[key] for key in SEMANTIC_CONFIG_FIELDS}
    config["assets"] = {
        key: {"sha256": asset["sha256"], "bytes": asset["bytes"]}
        for key, asset in value["assets"].items()
    }
    current = hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    prior = {
        key: item
        for key, item in config.items()
        if key not in {"encoder_version", "special_tokens", "padding"}
    }
    previous = hashlib.sha256(
        json.dumps(prior, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    source = (root / name).read_text(encoding="utf-8")
    tree = ast.parse(source)
    literals = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    assignments: dict[str, list[ast.AST]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            assignments.setdefault(node.id, []).append(node)
    statements = {
        node.targets[0].id: node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and len(assignments[node.targets[0].id]) == 1
    }
    output: Candidates = {}

    def register(node: ast.AST | None, digest: str, reason: str) -> bool:
        if (
            isinstance(node, ast.Constant)
            and node.value == digest
            and source.count(digest) == 1
            and sum(part.count(digest) for part in literals) == 1
        ):
            output[(node.lineno, hashlib.sha1(digest.encode()).hexdigest())] = reason
            return True
        return False

    current_valid = register(
        statements.get("FROZEN_MODEL_CONFIG_SHA256"),
        current,
        "verified_semantic_configuration_sha256",
    )
    history = statements.get("MODEL_FREEZE_CHANGE")
    if not current_valid or not isinstance(history, ast.Dict):
        return output
    if any(
        not isinstance(key, ast.Constant) or not isinstance(key.value, str)
        for key in history.keys
    ):
        return output
    fields = {
        key.value: item
        for key, item in zip(history.keys, history.values, strict=True)
        if isinstance(key, ast.Constant)
    }
    expected_fields = {
        "date",
        "previous_config_sha256",
        "current_config_sha256",
        "reason",
        "evaluation_executed_before_change",
        "query_or_label_changes",
    }
    if len(fields) != len(history.keys) or set(fields) != expected_fields:
        return output
    current_reference = fields["current_config_sha256"]
    if (
        not isinstance(current_reference, ast.Name)
        or current_reference.id != "FROZEN_MODEL_CONFIG_SHA256"
        or not isinstance(fields["date"], ast.Constant)
        or fields["date"].value != "2026-10-28"
        or not isinstance(fields["reason"], ast.Constant)
        or fields["reason"].value
        != (
            "Prospective manifest clarification: encoder version, special tokens and "
            "padding are explicit before the first retrieval evaluation."
        )
        or any(
            not isinstance(field, ast.Constant) or field.value is not False
            for field in (
                fields["evaluation_executed_before_change"],
                fields["query_or_label_changes"],
            )
        )
    ):
        return output
    register(
        fields["previous_config_sha256"],
        previous,
        "verified_prior_semantic_projection_sha256",
    )
    return output


def rc_metadata_candidates(root: Path, name: str) -> Candidates:
    """Classify only reverified canonical proposal digests, never approval claims."""
    if name != "release/rc-manifest.json":
        return {}
    # Direct script execution starts with scripts/ on sys.path rather than its
    # parent. Load the same repository's verifier only for this one artifact.
    project = str(Path(__file__).resolve().parents[1])
    if project not in sys.path:
        sys.path.insert(0, project)
    try:
        from scripts.rc_manifest import verify

        verification = verify(root)
        content = (root / name).read_text(encoding="utf-8")
        document = json.loads(content, object_pairs_hook=unique_object)
        body = dict(document)
        claimed = body.pop("manifest_sha256")
        computed = hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        if (
            verification["status"] != "proposal_verified"
            or verification["g4"] != "blocked"
            or claimed != computed
            or verification["manifest_sha256"] != computed
            or content != json.dumps(document, indent=2, sort_keys=True) + "\n"
        ):
            return {}
    except (
        ImportError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ):
        return {}

    allowed: Counter[tuple[str, str]] = Counter()
    for key, value in document["source"]["files"].items():
        allowed[(key, value)] += 1
    for values in document["inputs"].values():
        for key, value in values.items():
            allowed[(key, value)] += 1
    for key in ("base_commit", "tree_sha256"):
        allowed[(key, document["source"][key])] += 1
    allowed[("manifest_sha256", computed)] += 1
    strings = json_strings(document)
    uses: Counter[str] = Counter()
    for (_, value), count in allowed.items():
        uses[value] += count
    candidates: Candidates = {}
    for number, key, value, lexical in json_properties(content):
        if (
            (key, value) in allowed
            and lexical == value
            and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value)
            and content.count(value) == uses[value]
            and sum(part.count(value) for part in strings) == uses[value]
        ):
            candidates[(number, hashlib.sha1(value.encode()).hexdigest())] = (
                "verified_rc_proposal_digest"
            )
    return candidates


def scan_files(root: Path, files: list[str]) -> dict[str, Any]:
    scan = subprocess.run(
        ["detect-secrets", "scan", "--no-verify", "--", *files],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    if scan.stderr.strip():
        raise RuntimeError("Secret scanner reported warnings or errors")
    results = json.loads(scan.stdout)["results"]
    if not isinstance(results, dict) or any(name not in files for name in results):
        raise RuntimeError("Secret scanner reported an unselected file")
    return results


def main() -> int:
    """Scan repository files without printing their content or secret hashes."""
    root = Path(__file__).resolve().parents[1]
    inventory = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=root,
        capture_output=True,
        check=True,
    )
    files = sorted(set(inventory.stdout.decode().rstrip("\0").split("\0")))
    if not files or files == [""]:
        raise RuntimeError("No repository files were selected for secret scanning")
    for name in files:
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise RuntimeError("Selected secret-scan input is not a regular local file")
        path.read_bytes()
    results = scan_files(root, files)
    findings = []
    exemptions: Counter[str] = Counter()

    def record(name: str, items: list[dict[str, Any]], candidates: Candidates) -> None:
        for item in items:
            reason = candidates.get((item["line_number"], item["hashed_secret"]))
            permitted_type = (
                item["type"] == "Base64 High Entropy String"
                if reason
                in {
                    "declared_environment_project_path",
                    "declared_npm_sha512_integrity",
                }
                else item["type"] == "Hex High Entropy String"
            )
            if reason is not None and permitted_type:
                exemptions[reason] += 1
            else:
                findings.append(
                    {"file": name, "line": item["line_number"], "type": item["type"]}
                )

    decoded_count = 0
    for name in files:
        candidates = metadata_candidates(root, name)
        candidates.update(source_digest_candidates(root, name))
        candidates.update(semantic_metadata_candidates(root, name))
        candidates.update(semantic_config_candidates(root, name))
        candidates.update(rc_metadata_candidates(root, name))
        npm_candidates, snapshots = embedded_npm_candidates(root, name)
        candidates.update(npm_candidates)
        record(name, results.get(name, []), candidates)
        for snapshot_path, content, decoded_candidates in snapshots:
            with TemporaryDirectory(prefix="opspilot-secret-scan-") as temporary:
                scan_root = Path(temporary)
                filename = "embedded-snapshot.json"
                (scan_root / filename).write_text(content, encoding="utf-8")
                decoded_results = scan_files(scan_root, [filename])
            record(
                f"{name}::files/{snapshot_path}",
                decoded_results.get(filename, []),
                decoded_candidates,
            )
            decoded_count += 1
    print(
        json.dumps(
            {
                "selected_files": len(files),
                "decoded_lock_snapshots": decoded_count,
                "metadata_exemptions": dict(exemptions),
                "findings": findings,
            },
            indent=2,
        )
    )
    return 1 if findings else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        SyntaxError,
        subprocess.SubprocessError,
    ):
        # Scanner stderr and malformed output can contain source snippets.
        print(json.dumps({"error": "Secret scan could not complete safely"}))
        sys.exit(2)
