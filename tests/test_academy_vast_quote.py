"""Exercise selection and budget enforcement without a provider account."""

import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts.academy import vast_quote
from venom_core.infrastructure.providers.vast.models import (
    CostQuote,
    WorkloadProfile,
    now,
)


def offer(identifier, hourly, total, *, share="1", status="eligible"):
    return SimpleNamespace(
        status=status,
        offer={
            "id": identifier,
            "cpu_ram": "64000",
            "gpu_frac": share,
            "compute_cap": 890,
        },
        quote=CostQuote(
            hourly_usd=Decimal(hourly),
            storage_hourly_usd=Decimal("0"),
            transfer_usd=Decimal("0"),
            total_usd=Decimal(total),
            samples_minutes_usd={},
            rates={},
            unknown=[],
        ),
    )


@pytest.fixture
def planner(tmp_path, monkeypatch):
    profile = WorkloadProfile(
        name="Gemma",
        cpu_arch="amd64",
        image="example/kvm@sha256:" + "a" * 64,
        vm_required=True,
        min_cpu_ram_mb=48000,
        upload_gb=5,
    )
    ssh = {
        "identity_file": str(tmp_path / "key"),
        "known_hosts": str(tmp_path / "known"),
    }
    monkeypatch.setattr(vast_quote, "ssh_profile", lambda _: ssh)
    env = Mock()
    env.client.account.return_value = {"credit": "0.61"}
    env.search.return_value = [
        offer(4, "0.36", "0.48", share="0.5"),
        offer(5, "0.51", "0.55"),
        offer(6, "0.38", "0.62"),
        offer(9, "0.39", "0.61"),
        offer(7, "0.4", "0.60"),
    ]
    chosen = env.search.return_value[-1]

    def plan(*args, check_offer):
        check_offer(chosen)
        env.journal.plan.return_value = SimpleNamespace(
            plan_id="planned",
            checksum="sealed",
            expires_at=now() + timedelta(minutes=10),
            assessment=chosen,
            ssh_identity_file=ssh["identity_file"],
            ssh_known_hosts=ssh["known_hosts"],
        )
        return env.journal.plan.return_value

    env.plan.side_effect = plan
    return env, profile


def test_select_plan_once_without_renting(planner, tmp_path):
    env, profile = planner
    args = (
        env,
        profile,
        tmp_path / "plan.json",
        "gemma",
        Decimal("0.5"),
        Decimal("0.8"),
        tmp_path / "profile.json",
    )
    receipt = vast_quote.save_plan(*args)
    assert receipt["offer"] == 7
    assert receipt["binding"]["profile"]["min_compute_cap"] == 800
    assert env.plan.call_args.args[0].min_compute_cap == 800
    assert "min_compute_cap" not in profile.model_dump(mode="json")
    assert receipt["rented"] is False
    assert env.plan.call_args.args[1] == 7
    assert env.plan.call_args.args[-1] == "destroy"
    assert env.plan.call_args.args[3] == Decimal("0.61")
    assert vast_quote.save_plan(*args) == receipt
    assert env.plan.call_count == 1
    assert env.search.call_count == 1
    env.create.assert_not_called()


def test_exhausted_credit_prevents_plan(planner, tmp_path):
    env, profile = planner
    env.client.account.return_value = {"credit": "0.20"}
    output = tmp_path / "plan.json"
    with pytest.raises(ValueError, match="no_vast_offer_within_budget"):
        vast_quote.save_plan(
            env,
            profile,
            output,
            "gemma",
            Decimal("0.5"),
            Decimal("0.8"),
            tmp_path / "profile.json",
        )
    env.plan.assert_not_called()
    env.create.assert_not_called()
    assert not output.exists()


def test_campaign_reuses_plan_receipt_with_matching_scope(planner, tmp_path):
    from scripts.academy.gemma_vast_campaign import _plan_from_receipt

    env, profile = planner
    receipt_path = tmp_path / "plan.json"
    receipt = vast_quote.save_plan(
        env,
        profile,
        receipt_path,
        "gemma",
        Decimal("0.5"),
        Decimal("0.8"),
        tmp_path / "profile.json",
    )
    job = {
        "campaign_id": "gemma",
        "max_cost_microusd": 800000,
        "plan_receipt": str(receipt_path),
    }
    assert _plan_from_receipt(job) == receipt
    for changes in (
        {"campaign_id": "other"},
        {"max_cost_microusd": 800001},
        {"plan_id": "other"},
    ):
        with pytest.raises(ValueError, match="rental_plan_receipt_mismatch"):
            _plan_from_receipt({**job, **changes})


def test_quote_only_overwrites_previous_quote(planner, tmp_path, monkeypatch):
    env, profile = planner
    output = tmp_path / "report.json"
    report = Mock(side_effect=[{"offers": []}, {"offers": [{"offer": 9}]}])
    monkeypatch.setattr(vast_quote, "quote", report)
    for count in (0, 1):
        vast_quote.save_quote(profile, output)
        assert len(json.loads(output.read_text())["offers"]) == count
    output.unlink()
    receipt = vast_quote.save_plan(
        env, profile, output, "gemma", Decimal("0.5"), Decimal("0.8"), tmp_path / "cfg"
    )
    with pytest.raises(ValueError, match="vast_quote_output_not_report"):
        vast_quote.save_quote(profile, output)
    assert report.call_count == 2
    assert json.loads(output.read_text()) == receipt


def test_private_plan_output_fails_before_side_effects(planner, tmp_path):
    env, profile = planner
    output = tmp_path / "secrets" / "plan.json"
    with pytest.raises(ValueError, match="operator_path_sensitive"):
        vast_quote.save_plan(
            env,
            profile,
            output,
            "gemma",
            Decimal("0.5"),
            Decimal("0.8"),
            tmp_path / "cfg",
        )
    env.plan.assert_not_called()
    env.search.assert_not_called()
    assert not output.parent.exists()


def test_quote_allows_unknown_gpu_name(planner, monkeypatch):
    from contextlib import nullcontext

    env, profile = planner
    env.client.instances.return_value = []
    env.client.volumes.return_value = []
    rental = Mock()
    rental._service.return_value = nullcontext(env)
    monkeypatch.setattr(vast_quote.VastTextRental, "from_settings", lambda: rental)
    monkeypatch.setattr(vast_quote, "verify_template", Mock())
    offers = vast_quote.quote(profile)["offers"]
    assert offers
    assert all(row["gpu"] is None for row in offers)


def test_refreshed_offer_rejected_before_save(planner, tmp_path):
    env, profile = planner

    def changed(*args, check_offer):
        check_offer(offer(7, "0", "0.1"))
        env.journal.save_plan()

    env.plan.side_effect = changed
    with pytest.raises(ValueError, match="vast_offer_changed"):
        vast_quote.save_plan(
            env,
            profile,
            tmp_path / "plan.json",
            "gemma",
            Decimal("0.5"),
            Decimal("0.8"),
            tmp_path / "cfg",
        )
    env.journal.save_plan.assert_not_called()
