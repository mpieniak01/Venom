"""One operator-wide conversation avatar snapshot, independent of Studio drafts."""

import json
import os
from math import pi
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal
from uuid import uuid4
from zipfile import ZipFile

from fastapi import (
    APIRouter,
    Depends,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic.alias_generators import to_camel

from venom_core.api.operator_origin import require_operator_origin
from venom_core.api.transport_access import (
    is_localhost_request,
    require_operator_request,
)
from venom_core.config import SETTINGS

router = APIRouter(
    prefix="/api/v1/avatar/profile",
    tags=["avatar"],
    dependencies=[Depends(require_operator_request)],
)
BUILTIN = "tripo-p2-open-mouth"
MIB = 1024 * 1024
Unit = Annotated[float, Field(ge=0, le=1)]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
Asset = Literal["model", "skin", "iris", "lips"]


class ProfileFields(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, allow_inf_nan=False)


class Region(ProfileFields):
    mode: Literal["original", "color", "texture"]
    color: Color
    strength: Unit
    sclera: Literal["auto", "white", "off"] | None = None
    iris_preset: (
        Literal[
            "brown",
            "brownlight",
            "green",
            "bluegreen",
            "grey",
            "ice",
            "lightblue",
            "blue",
            "deepblue",
        ]
        | None
    ) = None
    lip_preset: Literal["rose", "peach", "cocoa"] | None = None


class Face(ProfileFields):
    iris: Region | None = None
    lips: Region | None = None


class Appearance(ProfileFields):
    mode: Literal[
        "neural", "clay", "pearl", "copper", "natural", "original", "color", "texture"
    ]
    color: Color
    skin_preset: Literal["marble", "malachite"] | None = None
    effect_mode: Literal["overlay", "full", "legacy"] | None = None
    overlay: bool | None = None
    overlay_strength: Unit | None = None
    face: Face | None = None
    natural_face: Face | None = None


class Origin(ProfileFields):
    point: tuple[float, float, float]
    mesh_index: int | None = Field(default=None, ge=0)
    triangle: tuple[int, int, int] | None = None
    barycentric: tuple[float, float, float] | None = None


class Effect(ProfileFields):
    id: str | None = Field(default=None, min_length=1, max_length=256)
    name: str | None = Field(default=None, max_length=512)
    tint: Color | None = None
    surface: (
        Literal["crystal", "eclipse", "cyber", "lattice", "nova", "hologram"] | None
    ) = None
    origin: Origin | None = None
    direction: Literal["horizontal", "vertical"]
    gradation: Unit
    density: Unit
    glow: Unit
    speed: Unit


class AvatarView(ProfileFields):
    # OrbitControls angles in radians, independent of the viewport size.
    azimuth: float = Field(ge=-pi, le=pi)
    polar: float = Field(ge=0.15 * pi, le=0.85 * pi)
    # Relative to the preset distance for the current viewport.
    distance_scale: float | None = Field(default=None, ge=0.6, le=2)


class ConversationProfile(ProfileFields):
    model_id: str = Field(min_length=1, max_length=256)
    model_name: str = Field(min_length=1, max_length=512)
    appearance: Appearance
    effect: Effect
    effects_visible: bool
    has_effect: bool | None = None
    view: AvatarView | None = None
    jaw: Unit | None = None
    blink: Unit | None = None
    front: Literal["+Z", "+X", "−Z", "−X"] | None = None


class Snapshot(BaseModel):
    revision: str
    profile: ConversationProfile
    assets: dict[Asset, str]


class AvatarProfileError(BaseModel):
    detail: str


def _path() -> Path:
    return Path(SETTINGS.STATE_FILE_PATH).parent / "conversation-avatar.zip"


def _asset_name(key: str, upload: UploadFile) -> str:
    extension = Path(upload.filename or "").suffix.lower()
    model = key == "model"
    allowed = (
        {".glb", ".obj", ".fbx", ".gltf"}
        if model
        else {".jpg", ".jpeg", ".png", ".webp"}
    )
    if extension not in allowed or not upload.size:
        raise HTTPException(422, "Invalid avatar asset")
    if upload.size > (32 if model else 12) * MIB:
        raise HTTPException(413, "Avatar asset too large")
    return key + extension


@router.post(
    "",
    response_model_exclude_none=True,
    responses={
        413: {
            "description": "Avatar asset exceeds the upload limit",
            "model": AvatarProfileError,
        },
        422: {
            "description": "Invalid avatar profile, asset, or model selection",
            "content": {
                "application/json": {
                    "schema": {
                        "anyOf": [
                            {"$ref": "#/components/schemas/HTTPValidationError"},
                            {"$ref": "#/components/schemas/AvatarProfileError"},
                        ]
                    }
                }
            },
        },
    },
)
def publish_profile(
    request: Request,
    profile: Annotated[str, Form(max_length=16384)],
    model: UploadFile | None = None,
    skin: UploadFile | None = None,
    iris: UploadFile | None = None,
    lips: UploadFile | None = None,
) -> Snapshot:
    if is_localhost_request(request):
        require_operator_origin(request, "avatar_profile_origin_denied")
    try:
        settings = ConversationProfile.model_validate_json(profile)
    except ValidationError as exc:
        raise HTTPException(422, "Invalid avatar profile") from exc
    if (settings.model_id == BUILTIN) != (model is None):
        raise HTTPException(422, "Avatar model mismatch")
    uploads: dict[Asset, UploadFile | None] = {
        "model": model,
        "skin": skin,
        "iris": iris,
        "lips": lips,
    }
    names = {key: _asset_name(key, file) for key, file in uploads.items() if file}
    snapshot = Snapshot(revision=uuid4().hex, profile=settings, assets=names)
    target = _path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as temp:
        staging = Path(temp.name)
    try:
        with ZipFile(staging, "w") as archive:
            archive.writestr(
                "manifest", snapshot.model_dump_json(by_alias=True, exclude_none=True)
            )
            for key, upload in uploads.items():
                if upload:
                    archive.writestr(key, upload.file.read())
        os.replace(staging, target)
    finally:
        staging.unlink(missing_ok=True)
    return snapshot


@router.get("", response_model_exclude_none=True)
def read_profile(response: Response) -> Snapshot | None:
    response.headers["Cache-Control"] = "no-store"
    try:
        with ZipFile(_path()) as archive:
            return Snapshot.model_validate_json(archive.read("manifest"))
    except FileNotFoundError:
        return None


@router.get(
    "/assets/{key}",
    response_class=Response,
    responses={
        404: {"description": "Avatar asset is missing", "model": AvatarProfileError},
        409: {
            "description": "Avatar profile revision has changed",
            "model": AvatarProfileError,
        },
    },
)
def read_asset(key: Asset, revision: str) -> Response:
    try:
        with ZipFile(_path()) as archive:
            if json.loads(archive.read("manifest"))["revision"] != revision:
                raise HTTPException(409, "Avatar profile changed")
            return Response(
                archive.read(key),
                media_type="application/octet-stream",
                headers={
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )
    except (FileNotFoundError, KeyError) as exc:
        raise HTTPException(404, "Missing avatar asset") from exc
