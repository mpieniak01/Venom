"""Shared chat adapter signing and signature validation."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from venom_core.services import adapter_management_service, adapter_metadata_service


def test_get_signature_returns_none_when_no_metadata(tmp_path: Path) -> None:
    assert (
        adapter_metadata_service.get_adapter_chat_signature(adapter_dir=tmp_path)
        is None
    )


def test_get_signature_returns_none_when_value_is_not_dict(tmp_path: Path) -> None:
    (tmp_path / "metadata.json").write_text(
        json.dumps({"chat_signature": "flat-string"}), encoding="utf-8"
    )
    assert (
        adapter_metadata_service.get_adapter_chat_signature(adapter_dir=tmp_path)
        is None
    )


def test_write_signature_persists_all_fields(tmp_path: Path) -> None:
    sig = adapter_metadata_service.write_adapter_chat_signature(
        adapter_dir=tmp_path,
        runtime_id="ollama",
        model_id="gemma3:latest",
        signer="academy-ui",
        conversion_mode="none",
    )
    assert sig["signed"] is True
    assert sig["runtime_id"] == "ollama"
    assert sig["model_id"] == "gemma3:latest"
    assert sig["signer"] == "academy-ui"
    # Round-trip read-back
    loaded = adapter_metadata_service.get_adapter_chat_signature(adapter_dir=tmp_path)
    assert loaded is not None
    assert loaded["runtime_id"] == "ollama"


def test_write_signature_defaults_signer_to_system_and_model_to_none(
    tmp_path: Path,
) -> None:
    sig = adapter_metadata_service.write_adapter_chat_signature(
        adapter_dir=tmp_path,
        runtime_id="vllm",
        model_id=None,
        signer=None,
        conversion_mode="merge_export",
    )
    assert sig["signer"] == "system"
    assert sig["model_id"] is None
    assert sig["conversion_mode"] == "merge_export"


def test_ensure_signature_raises_when_not_signed(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="ADAPTER_NOT_SIGNED_FOR_CHAT"):
        adapter_metadata_service.ensure_adapter_chat_signature(
            adapter_dir=tmp_path,
            runtime_id="ollama",
            model_id=None,
        )


def test_ensure_signature_raises_on_runtime_mismatch(tmp_path: Path) -> None:
    adapter_metadata_service.write_adapter_chat_signature(
        adapter_dir=tmp_path,
        runtime_id="ollama",
        model_id=None,
        signer="ci",
        conversion_mode="none",
    )
    with pytest.raises(ValueError, match="ADAPTER_SIGNATURE_RUNTIME_MISMATCH"):
        adapter_metadata_service.ensure_adapter_chat_signature(
            adapter_dir=tmp_path,
            runtime_id="vllm",
            model_id=None,
        )


def test_ensure_signature_raises_on_model_mismatch(tmp_path: Path) -> None:
    adapter_metadata_service.write_adapter_chat_signature(
        adapter_dir=tmp_path,
        runtime_id="ollama",
        model_id="gemma3:latest",
        signer="ci",
        conversion_mode="none",
    )
    with pytest.raises(ValueError, match="ADAPTER_SIGNATURE_MODEL_MISMATCH"):
        adapter_metadata_service.ensure_adapter_chat_signature(
            adapter_dir=tmp_path,
            runtime_id="ollama",
            model_id="llama3.2:latest",
        )


def test_ensure_signature_returns_on_exact_match(tmp_path: Path) -> None:
    adapter_metadata_service.write_adapter_chat_signature(
        adapter_dir=tmp_path,
        runtime_id="ollama",
        model_id="gemma3:latest",
        signer="ci",
        conversion_mode="none",
    )
    result = adapter_metadata_service.ensure_adapter_chat_signature(
        adapter_dir=tmp_path,
        runtime_id="ollama",
        model_id="gemma3:latest",
    )
    assert result["signed"] is True
    assert result["runtime_id"] == "ollama"


def _patch_adapter_dir(
    tmp_path: Path, adapter_id: str, *, create_adapter: bool = False
):
    """
    Return a context-manager pair that patches _runtime_service resolution helpers.
    If create_adapter=True, creates the adapter sub-path so existence checks pass.
    """
    adapter_dir = tmp_path / "adapters" / adapter_id
    if create_adapter:
        (adapter_dir / "adapter").mkdir(parents=True, exist_ok=True)
    else:
        adapter_dir.mkdir(parents=True, exist_ok=True)
    p1 = patch.object(
        adapter_management_service._runtime_service,
        "_resolve_academy_models_dir",
        return_value=tmp_path / "models",
    )
    p2 = patch.object(
        adapter_management_service._runtime_service,
        "_resolve_adapter_dir",
        return_value=adapter_dir,
    )
    return adapter_dir, p1, p2


def test_management_sign_adapter_raises_not_found_when_adapter_missing(
    tmp_path: Path,
) -> None:
    adapter_dir, p1, p2 = _patch_adapter_dir(tmp_path, "a1", create_adapter=False)
    with p1, p2, pytest.raises(FileNotFoundError):
        adapter_management_service.sign_adapter_for_chat(
            mgr=object(),
            adapter_id="a1",
            runtime_id="ollama",
            model_id=None,
            signer=None,
            conversion_mode="none",
            settings_obj=object(),
        )


def test_management_sign_adapter_success(tmp_path: Path) -> None:
    adapter_dir, p1, p2 = _patch_adapter_dir(tmp_path, "a1", create_adapter=True)
    with p1, p2:
        result = adapter_management_service.sign_adapter_for_chat(
            mgr=object(),
            adapter_id="a1",
            runtime_id="ollama",
            model_id="gemma3:latest",
            signer="academy-ui",
            conversion_mode="none",
            settings_obj=object(),
        )
    assert result["success"] is True
    assert result["adapter_id"] == "a1"
    assert result["signature"]["runtime_id"] == "ollama"


def test_management_ensure_signed_raises_not_found_when_adapter_missing(
    tmp_path: Path,
) -> None:
    adapter_dir, p1, p2 = _patch_adapter_dir(tmp_path, "b1", create_adapter=False)
    with p1, p2, pytest.raises(FileNotFoundError):
        adapter_management_service.ensure_adapter_signed_for_chat(
            settings_obj=object(),
            adapter_id="b1",
            runtime_id="ollama",
            model_id=None,
        )


def test_management_ensure_signed_succeeds_when_signature_present(
    tmp_path: Path,
) -> None:
    adapter_dir, p1, p2 = _patch_adapter_dir(tmp_path, "b1", create_adapter=True)
    adapter_metadata_service.write_adapter_chat_signature(
        adapter_dir=adapter_dir,
        runtime_id="ollama",
        model_id=None,
        signer="ci",
        conversion_mode="none",
    )
    with p1, p2:
        result = adapter_management_service.ensure_adapter_signed_for_chat(
            settings_obj=object(),
            adapter_id="b1",
            runtime_id="ollama",
            model_id=None,
        )
    assert result["signed"] is True
