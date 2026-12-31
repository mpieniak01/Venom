"""Configuration projections and the Flows audit summary use operator transport."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from venom_core.api.dependencies import get_control_plane_audit_trail
from venom_core.api.routes import workflow_configuration, workflow_control
from venom_core.api.schemas.workflow_control import ReasonCode, ResourceType
from venom_core.api.transport_access import TransportAccessMiddleware
from venom_core.config import SETTINGS
from venom_core.services import workflow_configuration as flows
from venom_core.services.control_plane_audit import ControlPlaneAuditTrail
from venom_core.services.runtime_controller import (
    ServiceInfo,
    ServiceStatus,
    ServiceType,
)

CONFIG = "/api/v1/workflow/configuration"
AUDIT = "/api/v1/workflow/control/audit"
SUMMARY = AUDIT + "?view=summary&resource_type=config"


@pytest.fixture
def trail():
    return ControlPlaneAuditTrail()


@pytest.fixture
def app(trail, monkeypatch):
    monkeypatch.setattr(SETTINGS, "VENOM_OPERATOR_ACCESS", "trusted_lan")
    monkeypatch.setattr(SETTINGS, "VENOM_LAN_ORIGINS", "http://venom.test:3300")
    app = FastAPI()
    app.add_middleware(TransportAccessMiddleware)
    app.include_router(workflow_configuration.router)
    app.include_router(workflow_control.router)
    app.dependency_overrides[get_control_plane_audit_trail] = lambda: trail
    return app


@pytest.fixture
def client(app):
    return TestClient(app, client=("127.0.0.1", 50000))


@pytest.fixture
def sources(monkeypatch):
    runtime = SimpleNamespace(
        provider="ollama",
        model_name="family/llama:3",
        runtime_id="ollama@https://secret-host/v1",
        endpoint="https://secret-host/v1",
    )
    config = {
        "AI_MODE": "HYBRID",
        "LLM_SERVICE_TYPE": "local",
        "HYBRID_CLOUD_PROVIDER": "google",
        "GOOGLE_API_KEY": "secret-api-key",
    }
    settings = Mock(return_value=(config, {"ACTIVE_PROVIDER": "env"}))
    runtime_reader = Mock(return_value=runtime)
    drift = Mock(return_value={"drift_detected": False, "endpoint": "secret-host"})
    services = Mock(
        return_value=[
            ServiceInfo(
                name="Nexus",
                service_type=ServiceType.NEXUS,
                status=ServiceStatus.RUNNING,
                pid=4242,
                last_log="secret-log",
            )
        ]
    )
    monkeypatch.setattr(flows, "get_active_llm_runtime", runtime_reader)
    monkeypatch.setattr(flows, "detect_runtime_drift", drift)
    monkeypatch.setattr(
        flows.config_manager, "get_effective_config_with_sources", settings
    )
    monkeypatch.setattr(flows.runtime_controller, "get_all_services_status", services)
    return SimpleNamespace(
        config=config,
        runtime=runtime,
        runtime_reader=runtime_reader,
        drift=drift,
        services=services,
        settings=settings,
    )


def test_local_runtime_and_hybrid_cloud_are_distinct_roles(client, sources):
    response = client.get(CONFIG)
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    assert "secret" not in response.text
    data = response.json()
    assert data["active_runtime"]["runtime_id"].startswith("runtime-")
    assert data["active_runtime"]["model"] == "family/llama:3"
    assert data["settings"] == {
        "ai_mode": "HYBRID",
        "provider": "google",
        "provider_source": "HYBRID_CLOUD_PROVIDER",
    }
    assert data["services"] == [{"id": "nexus", "name": "Nexus", "status": "running"}]
    assert data["warnings"] == data["section_errors"] == []
    sources.settings.assert_called_once_with(mask_secrets=True)


def test_runtime_conflict_and_provider_precedence(client, sources):
    sources.runtime.runtime_id = "local-id"
    sources.config.update(ACTIVE_PROVIDER="vllm", LLM_SERVICE_TYPE="ollama")
    sources.drift.return_value = {"drift_detected": True, "issues": ["secret"]}
    response = client.get(CONFIG)
    assert "secret" not in response.text
    data = response.json()
    assert data["active_runtime"]["runtime_id"] == "local-id"
    assert data["settings"]["provider_source"] == "ACTIVE_PROVIDER"
    assert data["settings"]["provider"] == "vllm"
    assert set(data["warnings"]) == {"runtime_drift", "provider_mismatch"}
    sources.config["ACTIVE_PROVIDER"] = ""
    sources.config["LLM_SERVICE_TYPE"] = "google"
    sources.runtime.provider = "google-gemini"
    sources.drift.side_effect = RuntimeError("secret")
    data = client.get(CONFIG).json()
    assert data["settings"]["provider_source"] == "LLM_SERVICE_TYPE"
    assert data["active_runtime"]["drift_detected"] is None
    assert data["warnings"] == []


def test_partial_results_and_no_fabricated_provider(client, sources):
    sources.config["AI_MODE"] = "LOCAL"
    sources.runtime.model_name = "/home/secret/model"
    sources.runtime.runtime_id = None
    sources.services.side_effect = RuntimeError("secret")
    response = client.get(CONFIG)
    assert "secret" not in response.text
    data = response.json()
    assert data["section_errors"] == ["services"]
    assert data["services"] == []
    assert data["settings"]["provider"] is None
    assert data["settings"]["provider_source"] is None
    assert data["active_runtime"]["model"] is None
    assert data["active_runtime"]["runtime_id"] is None
    sources.runtime.provider = ""
    sources.settings.side_effect = RuntimeError("secret")
    sources.services.side_effect = None
    data = client.get(CONFIG).json()
    assert data["section_errors"] == ["runtime", "settings"]
    assert data["active_runtime"] is data["settings"] is None
    assert data["services"]


def _record(trail, result, **kwargs):
    return trail.log_operation(
        triggered_by=kwargs.get("actor", "alice"),
        operation_type=kwargs.get("operation", "plan"),
        resource_type=kwargs.get("resource", ResourceType.CONFIG),
        resource_id="system",
        params=kwargs.get("params", {}),
        result=result,
        reason_code=ReasonCode.OPERATION_FAILED,
        duration_ms=10,
        error_message="secret-exception",
    )


def test_summary_filter_pagination_and_retention_of_full_contract(client, trail):
    assert client.get(SUMMARY).json()["entries"] == []
    first = _record(trail, "rejected", params={"changes_count": 2, "dry_run": False})
    second = _record(
        trail,
        "partial",
        operation="apply",
        actor="Bearer secret",
        params={
            "confirm_restart": True,
            "execution_ticket": "secret-ticket",
            "changes_count": True,
            "dry_run": "secret",
            "headers": {"token": "secret"},
        },
    )
    _record(trail, "rejected", resource=ResourceType.WORKFLOW)
    response = client.get(SUMMARY + "&page_size=1")
    assert "no-store" in response.headers["cache-control"]
    assert "secret" not in response.text
    assert "execution_ticket" not in response.text
    data = response.json()
    assert data["total_count"] == 2
    entry = data["entries"][0]
    assert "error_message" not in entry
    assert entry["operation_id"] == second
    assert entry["triggered_by"] == "unknown"
    assert entry["params"] == {"confirm_restart": True}
    assert entry["operation_type"] == "apply"
    page_two = client.get(SUMMARY + "&page_size=1&page=2").json()
    assert page_two["entries"][0]["operation_id"] == first
    filtered = client.get(SUMMARY + "&result=rejected").json()
    assert filtered["total_count"] == 1
    assert filtered["entries"][0]["params"] == {"changes_count": 2, "dry_run": False}
    assert filtered["entries"][0]["triggered_by"] == "alice"
    full = client.get(AUDIT + "?result=partial").json()["entries"][0]
    assert full["params"]["execution_ticket"] == "secret-ticket"
    assert full["error_message"] == "secret-exception"
    assert client.get(AUDIT + "?view=typo").status_code == 422


@pytest.mark.parametrize("result", ["success", "failure", "cancelled", "new_result"])
def test_summary_result_filter(client, trail, result):
    _record(trail, result)
    assert (
        client.get(SUMMARY + "&result=" + result).json()["entries"][0]["result"]
        == result
    )


@pytest.mark.parametrize("path", [CONFIG, AUDIT, SUMMARY])
def test_operator_access_and_verified_lan_proxy(app, client, sources, path):
    headers = {
        "host": "venom.test:3300",
        "x-venom-proxy": "1",
        "x-venom-client-address": "192.168.1.10",
        "x-venom-shared-entry": "1",
        "x-authenticated-user": "fake-admin",
    }
    assert TestClient(app).get(path, headers=headers).status_code == 403
    assert client.get(path, headers={**headers, "host": "wrong"}).status_code == 403
    assert client.get(path, headers=headers).status_code == 200


def test_shared_entry_cannot_forge_audit_identity():
    request = Request(
        {
            "type": "http",
            "venom.shared_entry": True,
            "client": ("127.0.0.1", 12000),
            "headers": [(b"x-authenticated-user", b"fake-admin")],
        }
    )
    assert workflow_control._extract_user_from_request(request) == "unknown"


def test_secret_like_identifiers_are_hidden(client, trail, sources):
    credential = "sk-" + "x" * 24
    sources.runtime.runtime_id = credential
    sources.runtime.model_name = credential
    _record(trail, "failure", actor=credential)
    assert credential not in client.get(CONFIG).text
    assert client.get(SUMMARY).json()["entries"][0]["triggered_by"] == "unknown"


def test_audit_error_is_opaque(client, trail, monkeypatch):
    monkeypatch.setattr(trail, "get_entries", Mock(side_effect=RuntimeError("secret")))
    response = client.get(SUMMARY)
    assert response.status_code == 500
    assert "secret" not in response.text
