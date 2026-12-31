"""Optional conversation extensions with host-owned turn context.

Correlation identifiers and actor categories carry no operator authorization.
Providers live outside the kernel so a model refresh does not recreate them.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import math
import time
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import uuid4

from venom_core.services.vision_conversation import VisionUnavailable

Actor = Literal["chat", "voice"]
Language = Literal["pl", "en", "de"]


@dataclass(frozen=True, slots=True)
class ConversationContext:
    task_id: str
    conversation_id: str
    actor: Actor
    created_at: float = field(default_factory=time.monotonic)
    deadline: float | None = None
    language: Language = "pl"
    target_device_id: str | None = None
    operator_access: bool = False
    direct: bool = False

    def __post_init__(self) -> None:
        if self.actor not in {"chat", "voice"} or self.language not in {
            "pl",
            "en",
            "de",
        }:
            raise ValueError("invalid_conversation_context")
        if not self.task_id or not self.conversation_id:
            raise ValueError("invalid_conversation_context")
        if not math.isfinite(self.created_at):
            raise ValueError("invalid_conversation_context")
        if self.deadline is None:
            object.__setattr__(self, "deadline", self.created_at + 30.0)
        elif not math.isfinite(self.deadline) or self.deadline < self.created_at:
            raise ValueError("invalid_conversation_context")


_context: ContextVar[ConversationContext | None] = ContextVar(
    "conversation_context", default=None
)
_default_registry: ConversationProviderRegistry | None = None


def current_conversation_context() -> ConversationContext | None:
    return _context.get()


@contextmanager
def conversation_turn(context: ConversationContext):
    token = _context.set(context)
    try:
        yield context
    finally:
        _context.reset(token)


def create_conversation_context(
    actor: Actor,
    *,
    task_id: str | None = None,
    conversation_id: str | None = None,
    language: str | None = None,
    timeout_s: float = 30.0,
    operator_access: bool = False,
    direct: bool = False,
) -> ConversationContext:
    now = time.monotonic()
    selected_language: Language = "pl"
    locale = (
        (language or "")
        .split(",", 1)[0]
        .split(";", 1)[0]
        .split("-", 1)[0]
        .strip()
        .lower()
    )
    if locale == "en":
        selected_language = "en"
    elif locale == "de":
        selected_language = "de"
    return ConversationContext(
        task_id=task_id or uuid4().hex,
        conversation_id=conversation_id or uuid4().hex,
        actor=actor,
        created_at=now,
        deadline=now + timeout_s,
        language=selected_language,
        operator_access=operator_access,
        direct=direct,
    )


def get_conversation_registry() -> ConversationProviderRegistry | None:
    return _default_registry


def set_conversation_registry(
    registry: ConversationProviderRegistry | None,
) -> ConversationProviderRegistry | None:
    global _default_registry
    previous, _default_registry = _default_registry, registry
    return previous


class ConversationProviderError(RuntimeError):
    def __init__(self, code: str, module_id: str | None = None):
        super().__init__(code)
        self.code, self.module_id = code, module_id


@dataclass(frozen=True, slots=True)
class _ProviderValue:
    value: Any


class ConversationProviderRegistry:
    def __init__(
        self,
        app: Any,
        factories: Callable[[], Mapping[str, Callable[[Any], Any]]] | None = None,
        *,
        isolate_failures: bool = False,
    ):
        self.app = app
        self.isolate_failures = isolate_failures
        self.failures: dict[str, str] = {}
        self._retry_after: dict[str, float] = {}
        self.factories = factories
        self.providers: dict[str, Any] = {}
        self._registered_factories: dict[str, Callable[[Any], Any]] = {}
        self._refresh_lock = asyncio.Lock()
        self._active: dict[asyncio.Task[Any], str] = {}
        self._prepared: dict[ConversationContext, dict[str, Any]] = {}
        self.closed = False

    def _turn_providers(
        self, text: str, context: ConversationContext
    ) -> dict[str, Any]:
        # A missing optional module must not send household questions to a model.
        # Keep the no-data reply out of module inventory, lifecycle and tool lists.
        providers = self.providers.copy()
        if "vision" not in providers and _OFFLINE_VISION.accepts(text, context):
            providers["vision"] = _OFFLINE_VISION
        return providers

    def _current_provider(self, module_id: str) -> Any:
        fallback = _OFFLINE_VISION if module_id == "vision" else None
        return self.providers.get(module_id, fallback)

    async def refresh(self) -> None:
        if self.closed or self.factories is None:
            return
        async with self._refresh_lock:
            if self.closed:
                return
            desired = dict(self.factories())
            for module_id in self.providers.copy():
                if self._registered_factories.get(module_id) is not desired.get(
                    module_id
                ):
                    await self.unregister(module_id)
            for module_id, factory in desired.items():
                if (
                    module_id in self.providers
                    or self._retry_after.get(module_id, 0) > time.monotonic()
                ):
                    continue
                try:
                    await self._initialize_provider(module_id, factory)
                except Exception:
                    if not self.isolate_failures:
                        raise
                    self.failures[module_id] = "provider_initialization_failed"
                    self._retry_after[module_id] = time.monotonic() + 30.0

    async def _discard_provider(self, module_id: str, provider: Any) -> None:
        task = asyncio.create_task(self._close_provider(module_id, provider))
        self._active[task] = module_id
        task.add_done_callback(self._provider_done)
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=2.0)
        except TimeoutError:
            task.cancel()
            self.failures[module_id] = "provider_close_failed"
        except ConversationProviderError:
            self.failures[module_id] = "provider_close_failed"

    async def _initialize_provider(
        self, module_id: str, factory: Callable[[Any], Any]
    ) -> None:
        provider = None
        try:
            created = factory(self.app)
            if inspect.isawaitable(created):
                created = await asyncio.wait_for(created, timeout=2.0)
            provider = created
            if self.closed:
                await self._discard_provider(module_id, provider)
                return
            await self.register(module_id, provider)
        except BaseException:
            if provider is not None and self.providers.get(module_id) is not provider:
                await self._discard_provider(module_id, provider)
            raise
        self._registered_factories[module_id] = factory
        self.failures.pop(module_id, None)
        self._retry_after.pop(module_id, None)

    async def register(self, module_id: str, provider: Any) -> None:
        if self.closed:
            raise ConversationProviderError("conversation_registry_closed")
        if not module_id or not inspect.iscoroutinefunction(
            getattr(provider, "handle", None)
        ):
            raise ConversationProviderError("conversation_provider_invalid", module_id)
        if module_id in self.providers:
            await self.unregister(module_id)
        self.providers[module_id] = provider

    async def unregister(self, module_id: str) -> None:
        provider = self.providers.pop(module_id, None)
        self._registered_factories.pop(module_id, None)
        if provider is None:
            return
        for task, owner in self._active.copy().items():
            if owner == module_id:
                task.cancel()
        for prepared in self._prepared.values():
            prepared.pop(module_id, None)
        try:
            if self.isolate_failures:
                close_task = asyncio.create_task(
                    self._close_provider(module_id, provider)
                )
                self._active[close_task] = module_id
                close_task.add_done_callback(self._provider_done)
                try:
                    await asyncio.wait_for(asyncio.shield(close_task), timeout=2.0)
                except TimeoutError:
                    close_task.cancel()
                    raise ConversationProviderError(
                        "conversation_provider_close_failed", module_id
                    ) from None
            else:
                await self._close_provider(module_id, provider)
        except ConversationProviderError:
            if not self.isolate_failures:
                raise
            self.failures[module_id] = "provider_close_failed"

    @staticmethod
    async def _close_provider(module_id: str, provider: Any) -> None:
        close = getattr(provider, "close", None)
        if callable(close):
            try:
                result = close()
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                raise ConversationProviderError(
                    "conversation_provider_close_failed", module_id
                ) from exc

    async def list_tools(self) -> dict[str, list[dict[str, Any]]]:
        """Expose provider-owned schemas, without global kernel plugin sharing."""
        if self.closed:
            return {}
        await self.refresh()
        catalog = {}
        for module_id, provider in self.providers.copy().items():
            getter = getattr(provider, "list_tools", None)
            if not callable(getter):
                continue
            tools = getter()
            if inspect.isawaitable(tools):
                tools = await tools
            if (
                not isinstance(tools, list)
                or len(tools) > 64
                or any(not isinstance(tool, dict) for tool in tools)
            ):
                raise ConversationProviderError(
                    "conversation_invalid_tool_catalog", module_id
                )
            try:
                payload = json.dumps(tools, allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise ConversationProviderError(
                    "conversation_invalid_tool_catalog", module_id
                ) from exc
            if len(payload) > 256 * 1024:
                raise ConversationProviderError(
                    "conversation_invalid_tool_catalog", module_id
                )
            if self.providers.get(module_id) is provider:
                catalog[module_id] = copy.deepcopy(tools)
        return catalog

    async def has_voice_providers(self) -> bool:
        """Refresh registered extensions before choosing a pre-generation voice route."""
        if self.closed:
            return False
        await self.refresh()
        return bool(self.providers) and not self.closed

    @staticmethod
    def _validate_context(context: ConversationContext) -> None:
        if not isinstance(context, ConversationContext):
            raise ConversationProviderError("conversation_context_required")
        assert context.deadline is not None

    async def prepare(self, text: str, context: ConversationContext) -> None:
        """Bind optional provider scope before classification or other planning."""
        if self.closed:
            raise ConversationProviderError("conversation_registry_closed")
        self._validate_context(context)
        await self.refresh()
        if context in self._prepared:
            return
        providers = {
            module_id: provider
            for module_id, provider in self._turn_providers(text, context).items()
            if not context.direct or getattr(provider, "supports_direct", False) is True
        }
        self._prepared[context] = providers
        with conversation_turn(context):
            for module_id, provider in providers.copy().items():
                if callable(getattr(provider, "prepare", None)):
                    await self._invoke(module_id, provider, "prepare", context, text)

    async def finish(self, context: ConversationContext) -> None:
        """Always release prepared scopes, including expired or cancelled turns."""
        self._validate_context(context)
        providers = self._prepared.pop(context, {})
        failure = None
        with conversation_turn(context):
            for module_id, provider in providers.copy().items():
                if not callable(getattr(provider, "finish", None)):
                    continue
                try:
                    await self._invoke(
                        module_id, provider, "finish", context, cleanup=True
                    )
                except ConversationProviderError as exc:
                    failure = failure or exc
        if failure is not None:
            raise failure

    async def _invoke(
        self,
        module_id: str,
        provider: Any,
        operation: str,
        context: ConversationContext,
        *args: Any,
        cleanup: bool = False,
    ) -> Any:
        assert context.deadline is not None
        remaining = 5.0 if cleanup else context.deadline - time.monotonic()
        if remaining <= 0:
            raise ConversationProviderError("conversation_deadline", module_id)
        method = getattr(provider, operation)
        if not inspect.iscoroutinefunction(method):
            raise ConversationProviderError("conversation_provider_invalid", module_id)
        task = asyncio.create_task(self._collect_value(method, args, context))
        self._active[task] = module_id
        task.add_done_callback(self._provider_done)
        try:
            # Bound the host wait even when provider cleanup suppresses cancellation.
            # The child remains tracked until its actual completion.
            outcomes = await asyncio.wait_for(
                asyncio.shield(asyncio.gather(task, return_exceptions=True)),
                timeout=remaining,
            )
        except TimeoutError as exc:
            task.cancel()
            raise ConversationProviderError("conversation_deadline", module_id) from exc
        except asyncio.CancelledError:
            task.cancel()
            raise
        except Exception as exc:
            raise ConversationProviderError(
                "conversation_provider_failed", module_id
            ) from exc
        result = self._resolve_outcome(module_id, provider, outcomes[0])
        if not cleanup:
            if self.closed or self._current_provider(module_id) is not provider:
                raise ConversationProviderError(
                    "conversation_provider_disabled", module_id
                )
            if time.monotonic() > context.deadline:
                raise ConversationProviderError("conversation_deadline", module_id)
        return result

    def _provider_done(self, task: asyncio.Task[Any]) -> None:
        self._active.pop(task, None)
        if not task.cancelled():
            task.exception()

    async def drain(self) -> None:
        """Observe pending provider cleanup without cancelling it through a waiter."""
        tasks = tuple(self._active)
        if tasks:
            await asyncio.gather(
                *(asyncio.shield(task) for task in tasks), return_exceptions=True
            )
            for task in tasks:
                self._provider_done(task)

    @staticmethod
    async def _collect_value(
        method: Callable[..., Any], args: tuple[Any, ...], context: ConversationContext
    ) -> _ProviderValue:
        return _ProviderValue(await method(*args, context))

    def _resolve_outcome(
        self, module_id: str, provider: Any, outcome: _ProviderValue | BaseException
    ) -> Any:
        if isinstance(outcome, _ProviderValue):
            return outcome.value
        if isinstance(outcome, asyncio.CancelledError):
            caller = asyncio.current_task()
            if caller is not None and caller.cancelling() > 0:
                raise outcome
            code = (
                "conversation_provider_disabled"
                if self.closed or self.providers.get(module_id) is not provider
                else "conversation_provider_cancelled"
            )
            raise ConversationProviderError(code, module_id) from outcome
        if isinstance(outcome, TimeoutError):
            raise ConversationProviderError(
                "conversation_deadline", module_id
            ) from outcome
        if isinstance(outcome, Exception):
            raise ConversationProviderError(
                "conversation_provider_failed", module_id
            ) from outcome
        raise outcome

    @staticmethod
    def _accepts(
        module_id: str, provider: Any, text: str, context: ConversationContext
    ) -> bool:
        """Prefilter unmatched text without renewing the original turn deadline."""
        predicate = getattr(provider, "accepts", None)
        if predicate is None:
            return True
        if not callable(predicate) or inspect.iscoroutinefunction(predicate):
            raise ConversationProviderError("conversation_provider_invalid", module_id)
        try:
            accepted = predicate(text, context)
        except Exception as exc:
            raise ConversationProviderError(
                "conversation_provider_failed", module_id
            ) from exc
        if type(accepted) is not bool:
            if inspect.iscoroutine(accepted):
                accepted.close()
            raise ConversationProviderError("conversation_provider_invalid", module_id)
        return accepted

    def match(self, text: str, context: ConversationContext) -> str | None:
        """Select an explicitly declared template without executing its handler."""
        if self.closed:
            raise ConversationProviderError("conversation_registry_closed")
        self._validate_context(context)
        providers = self._prepared.get(context, {})
        with conversation_turn(context):
            for module_id, provider in providers.items():
                if self._current_provider(module_id) is not provider:
                    continue
                if getattr(provider, "accepts", None) is not None and self._accepts(
                    module_id, provider, text, context
                ):
                    return module_id
        return None

    async def handle_selected(
        self, module_id: str, text: str, context: ConversationContext
    ) -> str:
        """Execute the bound handler after policy, without an LLM fallback."""
        self._validate_context(context)
        provider = self._prepared.get(context, {}).get(module_id)
        if (
            self.closed
            or provider is None
            or self._current_provider(module_id) is not provider
        ):
            raise ConversationProviderError("conversation_provider_disabled", module_id)
        with conversation_turn(context):
            if not self._accepts(module_id, provider, text, context):
                raise ConversationProviderError(
                    "conversation_template_changed", module_id
                )
            result = await self._invoke(module_id, provider, "handle", context, text)
        if not isinstance(result, str) or len(result) > 32_768:
            raise ConversationProviderError("conversation_invalid_output", module_id)
        return result

    async def _route(
        self, operation: str, text: str, context: ConversationContext
    ) -> str | None:
        if self.closed:
            raise ConversationProviderError("conversation_registry_closed")
        self._validate_context(context)
        await self.refresh()
        with conversation_turn(context):
            for module_id, provider in self._turn_providers(text, context).items():
                if not callable(getattr(provider, operation, None)):
                    continue
                if not self._accepts(module_id, provider, text, context):
                    continue
                result = await self._invoke(
                    module_id, provider, operation, context, text
                )
                if result is not None:
                    if not isinstance(result, str) or len(result) > 32_768:
                        raise ConversationProviderError(
                            "conversation_invalid_output", module_id
                        )
                    return result
        return None

    async def handle(self, text: str, context: ConversationContext) -> str | None:
        return await self._route("handle", text, context)

    async def urgent(self, text: str, context: ConversationContext) -> str | None:
        """Optional safety-only route; ordinary handling remains after policy."""
        return await self._route("urgent", text, context)

    async def close(self) -> None:
        self.closed = True
        failure = None
        async with self._refresh_lock:
            for module_id in self.providers.copy():
                try:
                    await self.unregister(module_id)
                except ConversationProviderError as exc:
                    failure = failure or exc
            self._prepared.clear()
        if failure is not None:
            raise failure


_OFFLINE_VISION = VisionUnavailable()


async def handle_conversation_turn(
    text: str, context: ConversationContext
) -> str | None:
    """Common host entrypoint; absent extensions leave ordinary chat intact."""
    registry = get_conversation_registry()
    if registry is None:
        return await _OFFLINE_VISION.handle(text, context)
    return await registry.handle(text, context)


async def handle_direct_conversation_turn(
    text: str, context: ConversationContext
) -> str | None:
    """Run only providers that opt into Direct, before model generation."""
    registry = get_conversation_registry()
    if registry is None:
        return await _OFFLINE_VISION.handle(text, context)
    try:
        await registry.prepare(text, context)
        provider_id = registry.match(text, context)
        if provider_id is None:
            return None
        return await registry.handle_selected(provider_id, text, context)
    finally:
        await registry.finish(context)


async def has_voice_providers() -> bool:
    registry = get_conversation_registry()
    return await registry.has_voice_providers() if registry is not None else False


async def prepare_conversation_turn(text: str, context: ConversationContext) -> None:
    registry = get_conversation_registry()
    if registry is not None:
        await registry.prepare(text, context)


async def finish_conversation_turn(context: ConversationContext) -> None:
    registry = get_conversation_registry()
    if registry is not None:
        await registry.finish(context)


async def urgent_conversation_turn(
    text: str, context: ConversationContext
) -> str | None:
    registry = get_conversation_registry()
    if registry is None:
        return None
    return await registry.urgent(text, context)
