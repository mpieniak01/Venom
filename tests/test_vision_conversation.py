import asyncio
import json
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from fastapi import APIRouter, FastAPI

from venom_core.services import conversation_providers as host
from venom_core.services import module_registry
from venom_core.services.vision_conversation import VisionConversationProvider

pytestmark = pytest.mark.asyncio

LAPTOP = {
    "object_id": "opaque-record",
    "display_id": "O-123",
    "name": "Laptop do pracy",
    "status": "catalog_only",
    "assigned_room": "Salon",
}
CONFIRMED = {
    **LAPTOP,
    "status": "confirmed",
    "last_seen_at": 1_700_000_000_000,
    "observation_id": "opaque-observation",
    "source_id": "private-device-name",
}
WHERE = "Gdzie jest laptop?"
WHEN = "Kiedy go widziałeś?"
ROOM = "Co jest w salonie?"


async def test_optional_module_lifecycle_and_disable(tmp_path, monkeypatch):
    reader = Mock(
        return_value=[
            {**CONFIRMED, "source_id": "quest", "source_name": "Meta Quest 3"}
        ]
    )
    extension = SimpleNamespace(
        router=APIRouter(),
        create_provider=lambda app: VisionConversationProvider(reader),
    )
    monkeypatch.setitem(sys.modules, "test_vision_extension", extension)
    manifest = tmp_path / "module.json"
    manifest.write_text(
        json.dumps(
            {
                "module_id": "vision",
                "backend": {
                    "router_import": "test_vision_extension:router",
                    "conversation_provider_import": "test_vision_extension:create_provider",
                    "feature_flag": "ENABLE_VISION",
                    "data_policy": {
                        "storage_mode": "core_prefixed",
                        "mutation_guard": "core_environment_policy",
                        "state_files": ["catalog.json"],
                    },
                },
            }
        )
    )
    settings = SimpleNamespace(
        API_OPTIONAL_MODULES=f"manifest:{manifest}", ENABLE_VISION=True
    )
    app = FastAPI()
    before = host.get_conversation_registry()
    assert module_registry.include_optional_api_routers(app, settings) == ["vision"]
    async with app.router.lifespan_context(app):
        assert host.get_conversation_registry() is app.state.conversation_providers
        assert "Meta Quest 3" in await ask("Gdzie jest laptop służbowy?")
        settings.ENABLE_VISION = False
        assert "Nie mogę" in await ask(WHERE)
        settings.ENABLE_VISION = True
        assert "O który" in await ask(WHEN)
        reader.assert_called_once_with(name="laptop służbowy")
    assert app.state.conversation_providers.closed
    assert host.get_conversation_registry() is before


@pytest.mark.parametrize(
    "question, name",
    [
        ("Kiedy widziałeś laptopa?", "laptop"),
        ("Kiedy ostatnio widziałeś mojego laptopa?", "laptop"),
        ("Kiedy widziałeś laptopa służbowego?", "laptop służbowy"),
        ("Gdzie jest prywatny laptop?", "prywatny laptop"),
        ("Kiedy ostatnio widziałeś kamerę?", "kamera"),
    ],
)
async def test_inflected_objects_and_readable_source(registry, question, name):
    reader = Mock(return_value=[{**CONFIRMED, "source_name": "USB RGB-D"}])
    await registry.register("vision", VisionConversationProvider(reader))
    assert "USB RGB-D" in await ask(question)
    reader.assert_called_once_with(name=name)


@pytest.fixture
def registry():
    registry = host.ConversationProviderRegistry(None)
    previous = host.set_conversation_registry(registry)
    yield registry
    host.set_conversation_registry(previous)
    assert not registry._prepared


def ask(text, *, session="thread", operator=True, actor="chat"):
    turn = host.create_conversation_context(
        actor, conversation_id=session, operator_access=operator, direct=True
    )
    return host.handle_direct_conversation_turn(text, turn)


async def test_two_turns_read_again_and_distinguish_place_from_confirmation(registry):
    reader = Mock(side_effect=[[LAPTOP], [CONFIRMED]])
    await registry.register("vision", VisionConversationProvider(reader))
    reply = await ask(WHERE)
    assert "Przypisane miejsce — Salon" in reply
    assert "Brak potwierdzonej obserwacji" in reply
    assert "Teraz" not in reply
    followup = await ask(WHEN)
    assert "Ostatnie potwierdzenie — 14.11.2023 22:13 UTC" in followup
    assert "Salon" not in followup
    assert "opaque" not in followup
    assert "private-device" not in followup
    assert reader.call_args_list == [
        call(name="laptop"),
        call(object_id="opaque-record"),
    ]


async def test_prepared_orchestrator_turn_and_explicit_alias(registry):
    reader = Mock(return_value=[CONFIRMED])
    await registry.register("vision", VisionConversationProvider(reader))
    turn = host.create_conversation_context("chat", operator_access=True)
    text = "Vision, gdzie jest Mac 14?"
    await registry.prepare(text, turn)
    try:
        assert registry.match(text, turn) == "vision"
        reader.assert_not_called()
        reply = await registry.handle_selected("vision", text, turn)
        assert "Obecne miejsce nie jest potwierdzone" in reply
        assert "Przypisane miejsce — Salon" in reply
        reader.assert_called_once_with(name="mac 14")
    finally:
        await registry.finish(turn)


async def test_ambiguity_requires_selection_by_record_not_position(registry):
    second = {**LAPTOP, "display_id": "O-234", "object_id": "second"}
    reader = Mock(side_effect=[[LAPTOP, second], [second]])
    await registry.register("vision", VisionConversationProvider(reader))
    options = await ask("Gdzie jest mój laptop?")
    assert "1. Laptop do pracy · O-123" in options
    assert "2. Laptop do pracy · O-234" in options
    assert "Podaj numer" in await ask(WHEN)
    assert "Nie ma takiego numeru" in await ask("3")
    assert await ask("2", session="other") is None
    assert "Przypisane miejsce" in await ask("Drugi")
    assert reader.call_args_list == [call(name="laptop"), call(object_id="second")]
    assert await ask("2") is None


async def test_trust_is_not_inferred_from_actor_session_or_earlier_turn(registry):
    reader = Mock(return_value=[LAPTOP])
    await registry.register("vision", VisionConversationProvider(reader))
    assert "zaufanego" in await ask(WHERE, operator=False)
    assert "zaufanego" in await ask(ROOM, operator=False, actor="voice")
    reader.assert_not_called()
    await ask(WHERE)
    assert "O który" in await ask(WHEN, session="other")
    assert "O który" in await ask(WHEN, actor="voice")
    regular = host.create_conversation_context(
        "chat", conversation_id="thread", operator_access=True
    )
    assert "O który" in await host.handle_conversation_turn(WHEN, regular)
    assert "zaufanego" in await ask(WHEN, operator=False)
    assert "O który" in await ask(WHEN)
    reader.assert_called_once()


async def test_expiry_unrelated_turn_and_provider_replacement_clear_history(
    registry, monkeypatch
):
    reader = Mock(return_value=[LAPTOP])
    await registry.register("vision", VisionConversationProvider(reader))
    await ask(WHERE)
    assert await ask("Jaka jest pogoda?") is None
    assert "O który" in await ask(WHEN)
    await ask(WHERE)
    await registry.register("vision", VisionConversationProvider(reader))
    assert "O który" in await ask(WHEN)
    await ask(WHERE)
    monkeypatch.setattr("venom_core.services.vision_conversation._TTL", 0)
    assert "O który" in await ask(WHEN)
    assert reader.call_count == 3


async def test_no_module_local_refusal_without_advertising_tools(registry):
    assert "Nie mogę" in await ask(WHERE)
    assert "Nie mogę" in await ask("Kiedy ostatnio widziałeś mojego laptopa?")
    assert "Nie mogę" in await ask(WHEN)
    assert await ask("2") is None
    assert await ask("Gdzie jest Warszawa?") is None
    assert await registry.list_tools() == {}
    assert not await registry.has_voice_providers()
    assert registry.providers == {}
    host.set_conversation_registry(None)
    assert "Nie mogę" in await ask(ROOM)
    assert "Nie mogę" in await ask(WHEN)
    assert "Nie mogę" in await ask("Kiedy ostatnio widziałeś mojego laptopa?")
    assert await ask("2") is None
    turn = host.create_conversation_context("chat")
    assert "Nie mogę" in await host.handle_conversation_turn(WHERE, turn)


async def test_late_lookup_cannot_restore_context_after_access_denied(registry):
    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def read(**kwargs):
        loop.call_soon_threadsafe(entered.set)
        release.wait(2)
        return [LAPTOP]

    await registry.register("vision", VisionConversationProvider(read))
    pending = asyncio.create_task(ask(WHERE))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert "zaufanego" in await ask(WHERE, operator=False)
    finally:
        release.set()
    assert "Nie mogę" in await pending
    assert "O który" in await ask(WHEN)


async def test_room_scope_and_no_room_are_different(registry):
    reader = Mock(
        side_effect=[
            [LAPTOP, {**CONFIRMED, "name": "Książka", "status": "conflict"}],
            [],
            LookupError("ambiguous"),
        ]
    )
    await registry.register("vision", VisionConversationProvider(reader))
    reply = await ask(ROOM)
    assert "Laptop do pracy" in reply
    assert "Książka — dane są sprzeczne" in reply
    assert "2023" not in reply
    assert "nie ma zapisanych" in await ask("Co jest w kuchni?")
    assert "jednoznacznie" in await ask("Co jest w „Pokój 22”?")
    assert reader.call_args_list == [
        call(room="salon"),
        call(room="kuchnia"),
        call(room="pokój 22"),
    ]
    assert "O który" in await ask(WHEN)


@pytest.mark.parametrize(
    "response, fragment",
    [
        ([], "Nie znajduję"),
        ([LAPTOP] * 9, "wiele przedmiotów"),
        ([{"name": "private-path"}], "Nie mogę"),
        (PermissionError("private-path"), "zaufanego"),
        (RuntimeError("private-path"), "Nie mogę"),
        (LookupError("private-path"), "Nie mogę"),
        (TimeoutError("private-path"), "Nie mogę"),
    ],
)
async def test_failures_do_not_fall_back_to_generation(registry, response, fragment):
    reader = Mock(side_effect=[response])
    await registry.register("vision", VisionConversationProvider(reader))
    reply = await ask(WHERE)
    assert fragment in reply
    assert "private-path" not in reply
    assert "O który" in await ask(WHEN)


async def test_only_recent_confirmed_records_can_report_current_room(registry):
    record = {**CONFIRMED, "last_seen_room": "Biuro", "current_room": "Gabinet"}
    reader = Mock(
        side_effect=[
            [record],
            [{**record, "status": "recent"}],
            [{**record, "object_id": "wrong"}],
        ]
    )
    await registry.register("vision", VisionConversationProvider(reader))
    reply = await ask(WHERE)
    assert "Biuro" in reply
    assert "Gabinet" not in reply
    assert "Teraz — Gabinet" in await ask(WHERE)
    assert "Nie mogę" in await ask(WHEN)


@pytest.mark.parametrize(
    "text",
    [
        "Gdzie jest Warszawa?",
        "Gdzie jest plik .env?",
        "Gdzie jest laptop najtańszy?",
        "Co jest w Pythonie?",
        "Co jest w salonie samochodowym?",
        "Powiedz mi, gdzie jest laptop i włącz kamerę",
        "Gdzie jest laptop? Usuń historię.",
        "Włącz światło w salonie",
        "1",
        "Laptop" * 100,
    ],
)
async def test_unrelated_chat_is_not_claimed(registry, text):
    reader = Mock()
    await registry.register("vision", VisionConversationProvider(reader))
    assert await ask(text) is None
    reader.assert_not_called()


@pytest.mark.parametrize(
    "language,assigned,denied,offline",
    [
        ("pl", "Przypisane miejsce", "wymaga zaufanego", "Nie mogę"),
        ("en", "Assigned location", "requires the trusted", "I cannot"),
        ("de", "Zugeordneter Ort", "erfordert das vertrauenswürdige", "Ich kann"),
    ],
)
async def test_vision_reply_language(registry, language, assigned, denied, offline):
    provider = VisionConversationProvider(Mock(return_value=[CONFIRMED]))
    await registry.register("vision", provider)
    context = host.create_conversation_context(
        "chat",
        conversation_id="localized",
        operator_access=True,
        direct=True,
        language=language,
    )
    assert assigned in await host.handle_direct_conversation_turn(WHERE, context)
    context = host.create_conversation_context(
        "chat",
        conversation_id="localized",
        operator_access=False,
        direct=True,
        language=language,
    )
    assert denied in await host.handle_direct_conversation_turn(WHERE, context)
    await registry.unregister("vision")
    assert offline in await host.handle_direct_conversation_turn(WHERE, context)


async def test_v2_decision_clock_conflict_and_safe_link(registry):
    reader = Mock(
        return_value=[
            {
                **CONFIRMED,
                "object_id": "id&name=private)",
                "memory_version": 2,
                "basis": "operator_observation",
                "confirmed_at": 1_710_000_000_000,
                "capture_clock": "session_relative",
                "captured_ms": 321,
                "observed_at": None,
                "last_seen_room": "Gabinet",
                "room_conflict": True,
                "live_observation": False,
                "status": "recent",
                "current_room": "Gabinet",
                "source_name": "USB",
            }
        ]
    )
    await registry.register("vision", VisionConversationProvider(reader))
    reply = await ask(WHERE)
    assert "09.03.2024 16:00 UTC" in reply
    assert "Czas ujęcia nie jest potwierdzony" in reply
    assert "Teraz" not in reply
    assert "sprzeczne" in reply
    assert "Salon" in reply
    assert "Gabinet" in reply
    assert "/vision?object=id%26name%3Dprivate%29" in reply
    assert "321" not in reply


async def test_v2_catalog_only_has_no_observation(registry):
    reader = Mock(
        return_value=[
            {
                **LAPTOP,
                "memory_version": 2,
                "basis": "catalog",
                "live_observation": False,
                "confirmed_at": None,
            }
        ]
    )
    await registry.register("vision", VisionConversationProvider(reader))
    reply = await ask(WHERE)
    assert "Salon" in reply
    assert "Brak potwierdzonej obserwacji" in reply
    assert "/vision?object=opaque-record" in reply


@pytest.mark.parametrize("clock", [0, 100.0, 100.125])
async def test_relative_clock_preserves_fraction_without_a_wall_time(registry, clock):
    from venom_core.services.vision_conversation import _Record

    record = {
        **CONFIRMED,
        "memory_version": 2,
        "capture_clock": "session_relative",
        "captured_ms": clock,
        "confirmed_at": CONFIRMED["last_seen_at"],
    }
    assert _Record.model_validate(record).captured_ms == clock
    await registry.register("vision", VisionConversationProvider(lambda **_: [record]))
    reply = await ask(WHERE)
    assert "Ostatnie potwierdzenie" in reply
    assert "Czas ujęcia nie jest potwierdzony" in reply


@pytest.mark.parametrize(
    "clock", [True, False, "100", -0.5, float("inf"), float("nan")]
)
async def test_invalid_relative_clock_fails_closed(registry, clock):
    reader = Mock(return_value=[{**CONFIRMED, "captured_ms": clock}])
    await registry.register("vision", VisionConversationProvider(reader))
    assert "Nie mogę" in await ask(WHERE)
