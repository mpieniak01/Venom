"""Read-only projection of stored Vision world evidence into chat replies."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


@dataclass(frozen=True)
class SpatialQuestion:
    kind: Literal["maps", "sources", "visibility", "calibration"]
    room: str = ""


ROOM_FORMS = {
    "salonie": "salon",
    "sypialni": "sypialnia",
    "kuchni": "kuchnia",
    "kuchnię": "kuchnia",
    "łazience": "łazienka",
    "łazienkę": "łazienka",
    "gabinecie": "gabinet",
    "biurze": "biuro",
    "garażu": "garaż",
    "jadalni": "jadalnia",
    "przedpokoju": "przedpokój",
    "pokoju": "pokój",
    "korytarzu": "korytarz",
}


def parse_spatial_question(phrase: str, *, explicit: bool) -> SpatialQuestion | None:
    if re.fullmatch(
        r"(?:jaki jest stan mapy (?:mieszkania|vision)|jakie mapy znasz|"
        r"jakie mapy ma vision|czy mapa mieszkania jest gotowa)",
        phrase,
    ) or (
        explicit
        and phrase in {"mapy", "stan map", "stan mapy", "map status", "kartenstatus"}
    ):
        return SpatialQuestion("maps")
    if re.fullmatch(
        r"(?:jakie kamery (?:są dostępne|znasz|ma vision)|jakie źródła ma vision)",
        phrase,
    ) or (explicit and phrase in {"kamery", "źródła", "sources", "quellen"}):
        return SpatialQuestion("sources")
    if phrase == "jaki jest stan kalibracji vision" or (
        explicit
        and phrase
        in {
            "kalibracja",
            "stan kalibracji",
            "jaki jest stan kalibracji",
            "calibration",
            "kalibrierung",
        }
    ):
        return SpatialQuestion("calibration")
    match = re.fullmatch(
        r"(?:które (?:kamery|źródła) (?:widzą|mogą obserwować)|"
        r"która kamera (?:widzi|może zobaczyć)|co widzi vision w) "
        r"(?:w pomieszczeniu )?(.+)",
        phrase,
    )
    if explicit and not match:
        match = re.fullmatch(
            r"(?:widoczność|visibility|sichtbarkeit|czy widzisz|czy możesz zobaczyć) (.+)",
            phrase,
        )
    if match:
        room = match[1].strip('"„”«»')
        if room and len(room) <= 96:
            return SpatialQuestion("visibility", ROOM_FORMS.get(room, room))
    return None


class _Projection(BaseModel):
    model_config = ConfigDict(strict=True, str_min_length=1, str_max_length=256)


class _MapRef(_Projection):
    map_id: str
    revision: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class _Map(_MapRef):
    status: Literal["pending", "validated", "invalid"]


class _RoomRef(_Projection):
    building_id: str
    level_id: str
    room_id: str


class _Room(_RoomRef):
    name: str


class _Source(_Projection):
    source_id: str
    name: str
    availability: Literal["unknown"]
    synchronization: Literal["unknown"]
    world_pose_available: Literal[False]


class _Calibration(_Projection):
    room: dict[str, str]
    source_id: str | None
    plane_id: str | None
    calibration_status: str | None
    projection_status: Literal["local", "unavailable"]
    created_at: str | None = None
    natural_error_cm: float | None = Field(ge=0, allow_inf_nan=False)
    map_position_available: Literal[False]
    world_pose_available: Literal[False]
    fusion_allowed: Literal[False]
    position_error_bound_m: None


class _Snapshot(_Projection):
    schema_version: Literal[1]
    basis: Literal["stored_evidence"]
    status: Literal["complete", "partial"]
    truncated: list[str] = Field(max_length=32)
    active_map: _MapRef | None
    maps: list[_Map] = Field(max_length=50)
    rooms: list[_Room] = Field(max_length=50)
    sources: list[_Source] = Field(max_length=50)
    calibrations: list[_Calibration] = Field(max_length=50)
    world_fusion_available: Literal[False]


_TEXT = {
    "pending": (
        "oczekuje na kwalifikację",
        "qualification pending",
        "Qualifizierung ausstehend",
    ),
    "validated": ("zwalidowana", "validated", "validiert"),
    "invalid": ("nieważna", "invalid", "ungültig"),
    "map_list": ("Zapisane mapy", "Stored maps", "Gespeicherte Karten"),
    "active": ("aktywna", "active", "aktiv"),
    "no_active": (
        "Brak potwierdzonej aktywnej mapy.",
        "No confirmed active map.",
        "Keine bestätigte aktive Karte.",
    ),
    "active_unknown": (
        "Aktywna mapa jest wskazana, ale jej status jest nieustalony.",
        "An active map is referenced, but its status is unknown.",
        "Eine aktive Karte ist referenziert, ihr Status ist jedoch unbekannt.",
    ),
    "no_maps": (
        "Brak dostępnych zapisów map.",
        "No available map records.",
        "Keine verfügbaren Karteneinträge.",
    ),
    "source_list": ("Źródła w rejestrze", "Registered sources", "Registrierte Quellen"),
    "no_sources": (
        "Brak dostępnych zapisów źródeł.",
        "No available source records.",
        "Keine verfügbaren Quelleneinträge.",
    ),
    "calibration_list": (
        "Lokalne kalibracje zapisanych obrazów",
        "Local calibrations of stored images",
        "Lokale Kalibrierungen gespeicherter Bilder",
    ),
    "check": (
        "błąd kontroli naturalnej",
        "natural check error",
        "Fehler der natürlichen Kontrollmessung",
    ),
    "profile_created": (
        "zapisano profil",
        "profile stored",
        "Profil gespeichert",
    ),
    "capture_time_unknown": (
        "Czas ujęcia kalibracyjnego nie jest potwierdzony.",
        "Calibration capture time is unconfirmed.",
        "Der Aufnahmezeitpunkt der Kalibrierung ist unbestätigt.",
    ),
    "no_calibration": (
        "Brak dostępnego potwierdzonego pomiaru dla tego zakresu.",
        "No confirmed measurement is available for this scope.",
        "Für diesen Bereich liegt keine bestätigte Messung vor.",
    ),
    "room_unknown": (
        "Nie rozpoznaję jednoznacznie pomieszczenia w zapisach Vision.",
        "I cannot uniquely identify the room in Vision records.",
        "Der Raum ist in Vision nicht eindeutig zuordenbar.",
    ),
    "room_unbound": (
        "powiązanie z pomieszczeniem niepotwierdzone",
        "room binding unconfirmed",
        "Raumzuordnung unbestätigt",
    ),
    "visibility": (
        "Źródła z zapisaną lokalną kalibracją w pomieszczeniu",
        "Sources with stored local calibration in the room",
        "Quellen mit gespeicherter lokaler Kalibrierung im Raum",
    ),
    "live_unknown": (
        "Aktualna dostępność, widoczność i synchronizacja źródeł są niepotwierdzone.",
        "Current source availability, visibility and synchronization are unconfirmed.",
        "Aktuelle Verfügbarkeit, Sichtbarkeit und Synchronisierung der Quellen sind unbestätigt.",
    ),
    "fusion_unknown": (
        "Brak potwierdzonego pomiaru wspólnej pozycji w przestrzeni i fuzji źródeł.",
        "No confirmed common spatial pose measurement or source fusion.",
        "Keine bestätigte gemeinsame Positionsmessung oder Quellenfusion.",
    ),
    "partial": (
        "Zapis jest niepełny; dostępne są tylko częściowe dane.",
        "The record is incomplete; only partial data is available.",
        "Der Datensatz ist unvollständig; nur Teildaten sind verfügbar.",
    ),
}


def _text(language: str, key: str) -> str:
    return _TEXT[key][{"pl": 0, "en": 1, "de": 2}[language]]


def _label(value: str) -> str:
    return re.sub(r"[^\w .+()-]", "", " ".join(value.split()))[:96]


def _maps(snapshot: _Snapshot, language: str) -> list[str]:
    lines = (
        [_text(language, "map_list")] if snapshot.maps else [_text(language, "no_maps")]
    )
    active_found = False
    for row in snapshot.maps:
        label = f"- {_label(row.map_id)} / {_label(row.revision)} — {_text(language, row.status)}"
        if (
            snapshot.active_map
            and _MapRef.model_validate(row.model_dump()) == snapshot.active_map
        ):
            label += f" ({_text(language, 'active')})"
            active_found = True
        lines.append(label)
    if not active_found:
        lines.append(
            _text(language, "active_unknown" if snapshot.active_map else "no_active")
        )
    return lines


def _room_key(room: _RoomRef) -> tuple[str, str, str]:
    return room.building_id, room.level_id, room.room_id


def _calibration_room(row: _Calibration) -> tuple[str, str, str]:
    return (
        row.room.get("building_id", ""),
        row.room.get("level_id", ""),
        row.room.get("room_id", ""),
    )


def _profile_timestamp(row: _Calibration, language: str) -> str:
    if row.created_at:
        try:
            stamp = datetime.fromisoformat(row.created_at)
            if stamp.tzinfo is not None:
                return f" ({_text(language, 'profile_created')} {stamp.astimezone(timezone.utc):%d.%m.%Y %H:%M} UTC)"
        except ValueError:
            pass
    return ""


def _calibrations(snapshot: _Snapshot, language: str, room: str) -> list[str]:
    sources = {row.source_id: _label(row.name) for row in snapshot.sources}
    rooms = {_room_key(row): row.name for row in snapshot.rooms}
    matches = [
        key for key, name in rooms.items() if " ".join(name.casefold().split()) == room
    ]
    if room and len(matches) != 1:
        return [_text(language, "room_unknown")]
    records = [
        row
        for row in snapshot.calibrations
        if row.source_id is not None
        and row.source_id in sources
        and row.plane_id is not None
        and row.calibration_status == "validated"
        and row.projection_status == "local"
        and (not room or _calibration_room(row) == matches[0])
    ]
    if not records:
        return [_text(language, "no_calibration")]
    if room:
        return [
            f"{_text(language, 'visibility')} {_label(rooms[matches[0]])}",
            *[
                f"- {name}"
                for name in sorted(
                    {
                        sources[row.source_id]
                        for row in records
                        if row.source_id is not None
                    }
                )
            ],
        ]
    lines = [_text(language, "calibration_list")]
    for row in records:
        assert row.source_id is not None and row.plane_id is not None
        error = ""
        if row.natural_error_cm is not None:
            error = f" — {_text(language, 'check')} {row.natural_error_cm:.2f} cm"
        room_name = _label(
            rooms.get(_calibration_room(row), _text(language, "room_unbound"))
        )
        lines.append(
            f"- {sources[row.source_id]} / {room_name} / {_label(row.plane_id)}{error}{_profile_timestamp(row, language)}"
        )
    return lines


def spatial_reply(query: SpatialQuestion, payload: dict, language: str) -> str:
    snapshot = _Snapshot.model_validate(payload)
    if query.kind == "maps":
        lines = _maps(snapshot, language)
    elif query.kind == "sources":
        lines = (
            [_text(language, "source_list")]
            if snapshot.sources
            else [_text(language, "no_sources")]
        )
        lines.extend(f"- {_label(source.name)}" for source in snapshot.sources)
    else:
        lines = _calibrations(snapshot, language, query.room)
        lines.append(_text(language, "capture_time_unknown"))
    if query.kind != "maps":
        lines.append(_text(language, "live_unknown"))
    lines.append(_text(language, "fusion_unknown"))
    if snapshot.status == "partial" or snapshot.truncated:
        lines.append(_text(language, "partial"))
    return "\n".join(lines)
