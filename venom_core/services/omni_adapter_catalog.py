"""Shared on-disk catalog for operator-installed Omni LoRA artifacts."""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from venom_core.utils.operator_files import RECORD_ID, digest, operator_path, read_json

SNAPSHOT_PIN = (
    Path(__file__).resolve().parents[2] / "scripts/llm/omni_native_snapshot.json"
)
ADAPTER_CONFIG = "adapter_config.json"
ADAPTER_WEIGHTS = "adapter_model.safetensors"

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
RecordId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")]
EvidenceLabel = Annotated[str, Field(min_length=1, max_length=512, pattern=r"\S")]

LANGUAGE_TARGET_MODULES = (
    "q_proj",
    "k_proj",
    "v_proj",
    "o_proj",
    "in_proj",
    "out_proj",
    "w1",
    "w2",
    "w3",
)

_MAX_CONFIG_BYTES = 16 * 1024
_MODEL_ALIASES = {"/inputs/model"}
_OPTIONAL_DEFAULTS: dict[str, object] = {
    "alora_invocation_tokens": None,
    "alpha_pattern": {},
    "arrow_config": None,
    "auto_mapping": None,
    "corda_config": None,
    "ensure_weight_tying": False,
    "eva_config": None,
    "exclude_modules": None,
    "fan_in_fan_out": False,
    "init_lora_weights": True,
    "kasa_config": None,
    "layer_replication": None,
    "layers_pattern": None,
    "layers_to_transform": None,
    "loftq_config": {},
    "lora_bias": False,
    "lora_ga_config": None,
    "megatron_config": None,
    "megatron_core": "megatron.core",
    "modules_to_save": None,
    "monteclora_config": None,
    "qalora_group_size": 16,
    "rank_pattern": {},
    "target_parameters": None,
    "trainable_token_indices": None,
    "use_bdlora": None,
    "use_dora": False,
    "use_qalora": False,
    "use_rslora": False,
    "velora_config": None,
}
_REQUIRED_CONFIG_FIELDS = {
    "base_model_name_or_path",
    "bias",
    "lora_alpha",
    "lora_dropout",
    "peft_type",
    "r",
    "target_modules",
    "task_type",
}
_LANGUAGE_SELECTOR = re.compile(r"model\\\.language_model\\\.\.\*\\\.\(([a-z0-9_|]+)\)")


_INVALID = "experiment_initial_adapter_invalid"
_MISSING = "experiment_initial_adapter_missing"
_CHANGED = "experiment_initial_adapter_changed"
_INCOMPATIBLE = "experiment_initial_adapter_incompatible"


class AdapterSource(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    identity: EvidenceLabel
    sha256: Digest


class _AdapterIdentity(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    adapter_id: RecordId
    label: EvidenceLabel
    model: EvidenceLabel
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    snapshot_sha256: Digest
    config_sha256: Digest
    weights_sha256: Digest
    source: AdapterSource


class AdapterEntry(_AdapterIdentity):
    schema_version: Literal[1]


class ReferencedAdapterEntry(_AdapterIdentity):
    schema_version: Literal[2]
    artifact_path: str = Field(max_length=1024)

    @field_validator("artifact_path")
    @classmethod
    def validate_artifact_path(cls, value: str) -> str:
        path = Path(value)
        parts = path.parts
        in_runs = parts[:1] == ("runs",) and len(parts) >= 2
        in_scoped_runs = any(
            parts[index : index + 2] == ("experiments", "runs")
            and len(parts) >= index + 3
            for index in (0, 1)
        )
        if (
            path.as_posix() != value
            or path.is_absolute()
            or not (in_runs or in_scoped_runs)
            or ".." in path.parts
            or chr(92) in value
            or any(ord(char) < 32 for char in value)
        ):
            raise ValueError(_INVALID)
        return value


_ENTRY = TypeAdapter(
    Annotated[
        AdapterEntry | ReferencedAdapterEntry, Field(discriminator="schema_version")
    ]
)


def resolve_registered_artifact(
    root: Path, entry: ReferencedAdapterEntry, *, artifact_root: Path | None = None
) -> Path:
    base = operator_path(root if artifact_root is None else artifact_root)
    return operator_path(base / entry.artifact_path, roots=(base,))


def _verify_artifact_hashes(
    entry: AdapterEntry | ReferencedAdapterEntry,
    hashes: Path,
    paths: dict[str, Path],
) -> None:
    expected = {
        ADAPTER_CONFIG: entry.config_sha256,
        ADAPTER_WEIGHTS: entry.weights_sha256,
    }
    try:
        unchanged = read_json(hashes) == expected and all(
            digest(paths[name]) == checksum for name, checksum in expected.items()
        )
    except ValueError as exc:
        raise ValueError(_CHANGED) from exc
    if not unchanged:
        raise ValueError(_CHANGED)


def read_entry(
    root: Path, adapter_id: str, *, artifact_root: Path | None = None
) -> tuple[Path, dict]:
    try:
        if not isinstance(adapter_id, str) or not RECORD_ID.fullmatch(adapter_id):
            raise ValueError(_INVALID)
        root = operator_path(root)
        record = operator_path(root / "adapters" / adapter_id)
        if not record.exists():
            raise ValueError(_MISSING)
        if not record.is_dir():
            raise ValueError(_INVALID)
        entry = _ENTRY.validate_python(read_json(record / "adapter.json"))
        directory = (
            resolve_registered_artifact(root, entry, artifact_root=artifact_root)
            if isinstance(entry, ReferencedAdapterEntry)
            else record
        )
        hashes = operator_path(record / "hashes.json")
        paths = {
            name: operator_path(directory / name)
            for name in (ADAPTER_CONFIG, ADAPTER_WEIGHTS)
        }
        if not hashes.is_file() or not all(path.is_file() for path in paths.values()):
            raise ValueError(_INVALID)
    except ValueError as exc:
        if str(exc) == _MISSING:
            raise
        raise ValueError(_INVALID) from exc
    if entry.adapter_id != adapter_id:
        raise ValueError(_INVALID)
    _verify_artifact_hashes(entry, hashes, paths)
    pin = read_json(SNAPSHOT_PIN)
    if (
        entry.model != pin["repo"]
        or entry.revision != pin["revision"]
        or entry.snapshot_sha256 != digest(SNAPSHOT_PIN)
    ):
        raise ValueError(_INCOMPATIBLE)
    # Training receipts and the chat worker use the same identity for both layouts.
    identity = entry.model_dump(mode="json", exclude={"artifact_path"})
    identity["schema_version"] = 1
    return directory, identity


def list_adapters(root: Path, *, artifact_root: Path | None = None) -> list[dict]:
    result = []
    for directory in sorted(operator_path(root / "adapters").glob("*")):
        try:
            _, entry = read_entry(root, directory.name, artifact_root=artifact_root)
        except (OSError, ValueError):
            continue
        result.append(entry)
    return result


def _check_inference_config(config: dict, entry: dict) -> None:
    metadata = {"revision", "peft_version", "inference_mode"}
    if (
        not _REQUIRED_CONFIG_FIELDS <= config.keys()
        or config.keys()
        - (_REQUIRED_CONFIG_FIELDS | _OPTIONAL_DEFAULTS.keys() | metadata)
        or any(
            config[key] != default
            for key, default in _OPTIONAL_DEFAULTS.items()
            if key in config
        )
    ):
        raise ValueError("experiment_initial_adapter_config_unsupported")
    dropout = config["lora_dropout"]
    if (
        config["base_model_name_or_path"] not in (*_MODEL_ALIASES, entry["model"])
        or config.get("revision") not in (None, entry["revision"])
        or config["peft_type"] != "LORA"
        or config["task_type"] != "CAUSAL_LM"
        or config["bias"] != "none"
        or type(config["r"]) is not int
        or type(config["lora_alpha"]) is not int
        or type(dropout) not in (int, float)
        or (isinstance(dropout, float) and math.isnan(dropout))
    ):
        raise ValueError("experiment_initial_adapter_recipe_mismatch")
    selector = config["target_modules"]
    match = (
        _LANGUAGE_SELECTOR.fullmatch(selector) if isinstance(selector, str) else None
    )
    modules = match[1].split("|") if match else []
    if (
        not modules
        or len(set(modules)) != len(modules)
        or set(modules) - set(LANGUAGE_TARGET_MODULES)
    ):
        raise ValueError("experiment_initial_adapter_modules_mismatch")


def resolve_for_inference(
    root: Path, adapter_id: str, *, artifact_root: Path | None = None
) -> tuple[Path, dict]:
    directory, entry = read_entry(root, adapter_id, artifact_root=artifact_root)
    with operator_path(directory / ADAPTER_CONFIG).open("rb") as stream:
        raw = stream.read(_MAX_CONFIG_BYTES + 1)
    if len(raw) > _MAX_CONFIG_BYTES or (
        hashlib.sha256(raw).hexdigest() != entry["config_sha256"]
    ):
        raise ValueError(_CHANGED)
    config = json.loads(raw.decode("utf-8"))
    if not isinstance(config, dict):
        raise ValueError(_INVALID)
    _check_inference_config(config, entry)
    return directory, entry
