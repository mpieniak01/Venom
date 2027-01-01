import asyncio
import json
import sys
import threading
from copy import deepcopy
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


def ask(text, *, session="thread", operator=True, actor="chat", language="pl"):
    turn = host.create_conversation_context(
        actor,
        conversation_id=session,
        operator_access=operator,
        direct=True,
        language=language,
    )
    return host.handle_direct_conversation_turn(text, turn)


@pytest.fixture
def world_reader():
    room = {"building_id": "home", "level_id": "ground", "room_id": "living"}
    map_ref = {"map_id": "h40-floor", "revision": "v1", "sha256": "a" * 64}
    source = {
        "source_id": "xiaomi",
        "name": "Xiaomi C500 Pro",
        "availability": "unknown",
        "synchronization": "unknown",
        "world_pose_available": False,
    }
    calibration = {
        "room": room,
        "source_id": "xiaomi",
        "plane_id": "floor",
        "natural_error_cm": 3.61,
        "calibration_status": "validated",
        "projection_status": "local",
        "created_at": "2026-12-30T12:34:56+00:00",
        "map_position_available": False,
        "world_pose_available": False,
        "fusion_allowed": False,
        "position_error_bound_m": None,
    }
    return Mock(
        return_value={
            "schema_version": 1,
            "basis": "stored_evidence",
            "status": "complete",
            "truncated": [],
            "active_map": map_ref,
            "maps": [
                {**map_ref, "status": "pending"},
                {**map_ref, "map_id": "quest-room", "status": "validated"},
            ],
            "rooms": [{**room, "name": "Salon"}],
            "sources": [source, {**source, "source_id": "usb", "name": "USB RGB-D"}],
            "calibrations": [calibration],
            "world_fusion_available": False,
            "private_path": "/home/private/dataset",
        }
    )


async def test_spatial_provider_replies_only_from_stored_evidence(
    registry, world_reader
):
    objects = Mock(return_value=[])
    await registry.register(
        "vision", VisionConversationProvider(objects, read_world_context=world_reader)
    )
    reply = await ask("Jaki jest stan mapy mieszkania?")
    assert "h40-floor / v1 — oczekuje na kwalifikację (aktywna)" in reply
    assert "quest-room / v1 — zwalidowana" in reply
    assert "Brak potwierdzonego pomiaru wspólnej pozycji" in reply
    assert "/home/private" not in reply and "a" * 64 not in reply
    sources = await ask("Jakie kamery są dostępne?")
    assert "Xiaomi C500 Pro" in sources and "USB RGB-D" in sources
    assert (
        "Aktualna dostępność, widoczność i synchronizacja źródeł są niepotwierdzone"
        in sources
    )
    visible = await ask("Które kamery widzą salon?")
    assert "zapisaną lokalną kalibracją" in visible and "Xiaomi C500 Pro" in visible
    assert "USB RGB-D" not in visible and "widoczność" in visible
    calibration = await ask("Vision, stan kalibracji")
    assert (
        "Xiaomi C500 Pro / Salon / floor — błąd kontroli naturalnej 3.61 cm"
        in calibration
    )
    assert "wspólnej pozycji" in calibration
    assert "zapisano profil 30.12.2026 12:34 UTC" in calibration
    assert "Czas ujęcia kalibracyjnego nie jest potwierdzony" in calibration
    assert world_reader.call_args_list == [call(limit=50)] * 4
    objects.assert_not_called()
    assert await ask("Włącz kamerę") is None
    assert await ask("Jaka jest mapa Europy?") is None


@pytest.mark.parametrize(
    "name, question",
    [
        ("Garaż", "Co widzi Vision w garażu?"),
        ("Biuro", "Co widzi Vision w biurze?"),
        ("Jadalnia", "Co widzi Vision w jadalni?"),
        ("Salon /  kuchnia", "Vision, visibility Salon / kuchnia"),
    ],
)
async def test_spatial_visibility_matches_original_room_name(
    registry, world_reader, name, question
):
    world_reader.return_value["rooms"][0]["name"] = name
    # A display label may collide after punctuation removal.
    if "/" in name:
        world_reader.return_value["rooms"].append(
            {
                "building_id": "home",
                "level_id": "ground",
                "room_id": "other",
                "name": "Salon kuchnia",
            }
        )
    await registry.register(
        "vision", VisionConversationProvider(Mock(), read_world_context=world_reader)
    )
    reply = await ask(question)
    assert "Xiaomi C500 Pro" in reply
    assert "widoczność i synchronizacja źródeł są niepotwierdzone" in reply


async def test_spatial_queries_in_orchestrator_and_unavailable_fallback(
    registry, world_reader
):
    objects = Mock(return_value=[LAPTOP])
    provider = VisionConversationProvider(objects, read_world_context=world_reader)
    await registry.register("vision", provider)
    assert "Laptop" in await ask(WHERE)
    assert "Dostęp do pamięci" in await ask("Vision, mapy", operator=False)
    world_reader.assert_not_called()
    assert "O który" in await ask(WHEN)
    assert "Laptop" in await ask(WHERE)
    assert "Registered sources" in await ask("Vision, sources", language="en")
    assert "O który" in await ask(WHEN)
    turn = host.create_conversation_context("chat", operator_access=True, language="de")
    text = "Vision, kalibrierung"
    await registry.prepare(text, turn)
    try:
        assert registry.match(text, turn) == "vision"
        assert (
            "Fehler der natürlichen Kontrollmessung"
            in await registry.handle_selected("vision", text, turn)
        )
    finally:
        await registry.finish(turn)
    fallback = VisionConversationProvider(objects)
    assert "nicht auf den Speicher" in await fallback.handle(text, turn)
    assert "nicht auf den Speicher" in await host.VisionUnavailable().handle(text, turn)


async def test_spatial_partial_unknown_and_invalid_evidence(registry, world_reader):
    payload = deepcopy(world_reader.return_value)
    payload.update(
        status="partial",
        truncated=["objects"],
        maps=[],
        active_map=None,
        calibrations=[],
        sources=[],
    )
    world_reader.return_value = payload
    await registry.register(
        "vision", VisionConversationProvider(Mock(), read_world_context=world_reader)
    )
    assert "Brak potwierdzonej aktywnej mapy" in await ask("Vision, stan map")
    assert "Brak dostępnych zapisów map" in await ask("Vision, stan map")
    assert "Zapis jest niepełny" in await ask("Vision, źródła")
    assert "Brak dostępnych zapisów źródeł" in await ask("Vision, źródła")
    assert "Brak dostępnego potwierdzonego pomiaru" in await ask("Vision, kalibracja")
    assert "Nie rozpoznaję jednoznacznie" in await ask("Vision, widoczność garaż")
    assert "Brak dostępnego potwierdzonego pomiaru" in await ask(
        "Vision, widoczność salon"
    )
    payload["active_map"] = {"map_id": "missing", "revision": "v1", "sha256": "b" * 64}
    assert "status jest nieustalony" in await ask("Vision, stan map")
    payload["world_fusion_available"] = True
    assert "Nie mogę" in await ask("Vision, mapy")
    world_reader.side_effect = PermissionError("private path")
    assert "Dostęp do pamięci" in await ask("Vision, mapy")
    world_reader.side_effect = OSError("private path")
    assert "Nie mogę" in await ask("Vision, mapy")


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


@pytest.mark.parametrize("operator", [False, True])
async def test_late_spatial_read_cannot_disclose_after_intervening_turn(
    registry, world_reader, operator
):
    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def read(**kwargs):
        loop.call_soon_threadsafe(entered.set)
        release.wait(2)
        return world_reader.return_value

    await registry.register(
        "vision",
        VisionConversationProvider(
            Mock(return_value=[LAPTOP]), read_world_context=read
        ),
    )
    pending = asyncio.create_task(ask("Vision, mapy"))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        reply = await ask(WHERE, operator=operator)
        assert ("Laptop" if operator else "zaufanego") in reply
    finally:
        release.set()
    answer = await pending
    assert "Nie mogę" in answer and "h40-floor" not in answer
    followup = await ask(WHEN)
    assert ("Laptop" if operator else "O który") in followup


async def test_late_spatial_read_cannot_disclose_after_unresolved_followup(
    registry, world_reader
):
    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()

    def read(**kwargs):
        loop.call_soon_threadsafe(entered.set)
        release.wait(2)
        return world_reader.return_value

    await registry.register(
        "vision",
        VisionConversationProvider(Mock(), read_world_context=read),
    )
    pending = asyncio.create_task(ask("Vision, mapy"))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert "O który" in await ask(WHEN)
    finally:
        release.set()
    answer = await pending
    assert "Nie mogę" in answer and "h40-floor" not in answer


@pytest.mark.parametrize(
    "language,expected",
    [
        ("pl", "Historia obserwacji jest niedostępna"),
        ("en", "Observation history is unavailable"),
        ("de", "Die Beobachtungshistorie ist nicht verfügbar"),
    ],
)
async def test_v2_history_unavailable_preserves_catalog_and_explicit_uncertainty(
    registry, language, expected
):
    row = {
        **LAPTOP,
        "memory_version": 2,
        "basis": "catalog",
        "observation_history_status": "unavailable",
    }
    await registry.register(
        "vision", VisionConversationProvider(Mock(return_value=[row]))
    )
    answer = await ask(WHERE, language=language)
    assert expected in answer and "Salon" in answer
    assert "Teraz" not in answer
