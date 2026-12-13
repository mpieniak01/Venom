"""Optional training metadata for legacy model catalog consumers."""

from collections.abc import Awaitable, Callable
from typing import Any

TrainableModelCatalog = Callable[..., Awaitable[list[Any]]]

_trainable_model_catalog: TrainableModelCatalog | None = None


def set_trainable_model_catalog(provider: TrainableModelCatalog | None) -> None:
    global _trainable_model_catalog
    _trainable_model_catalog = provider


def get_trainable_model_catalog() -> TrainableModelCatalog | None:
    return _trainable_model_catalog
