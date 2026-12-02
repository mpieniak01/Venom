from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field

from venom_core.api.schemas.connection_status import (
    ConnectionStatus as ConnectionStatus,
)
from venom_core.api.schemas.integrations import IntegrationEntry


class ConnectionProtocol(str, Enum):
    HTTP = "http"
    HTTPS = "https"
    WS = "ws"
    SSE = "sse"
    TCP = "tcp"


class ConnectionDirection(str, Enum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"
    BIDIRECTIONAL = "bidirectional"


class AuthType(str, Enum):
    NONE = "none"
    API_KEY = "api_key"
    OAUTH = "oauth"
    SERVICE_TOKEN = "service_token"


class SourceType(str, Enum):
    LOCAL = "local"
    CLOUD = "cloud"
    HYBRID = "hybrid"


class ApiConnection(BaseModel):
    observed_at: str | None = None
    source_component: str = Field(..., description="Nazwa komponentu źródłowego")
    target_component: str = Field(
        ..., description="Nazwa komponentu docelowego lub providera"
    )
    protocol: ConnectionProtocol = Field(..., description="Protokół komunikacji")
    direction: ConnectionDirection = Field(..., description="Kierunek połączenia")
    auth_type: AuthType = Field(..., description="Typ uwierzytelniania")
    source_type: SourceType = Field(..., description="Typ źródła (lokalne/chmura)")
    status: ConnectionStatus = Field(..., description="Status połączenia")
    description: Optional[str] = Field(None, description="Opis biznesowy połączenia")
    is_critical: bool = Field(
        False, description="Czy połączenie jest krytyczne dla działania systemu"
    )
    methods: List[str] = Field(
        default_factory=list, description="Lista dostępnych metod/endpointów"
    )


class ApiMapResponse(BaseModel):
    schema_version: int = 2
    integrations: List[IntegrationEntry] = Field(default_factory=list)
    generated_at: str | None = None

    internal_connections: List[ApiConnection] = Field(
        ..., description="Lista połączeń wewnętrznych"
    )
    external_connections: List[ApiConnection] = Field(
        ..., description="Lista połączeń zewnętrznych"
    )


class ConfigUpdateRequest(BaseModel):
    """Request do aktualizacji konfiguracji."""

    updates: dict


class RestoreBackupRequest(BaseModel):
    """Request do przywrócenia backupu."""

    backup_filename: str


class RuntimeConfigResponse(BaseModel):
    """Response model for runtime configuration."""

    status: str
    config: dict
    config_sources: dict


class ConfigUpdateResponse(BaseModel):
    """Response model for configuration update."""

    status: str
    message: str
    updated_keys: List[str] = Field(default_factory=list)
    restart_required: List[str] = Field(default_factory=list)


class ConfigBackupsResponse(BaseModel):
    """Response model for configuration backups list."""

    status: str
    backups: List[dict]
    count: int


class RestoreBackupResponse(BaseModel):
    """Response model for backup restoration."""

    status: str
    message: str
    restored_file: str
