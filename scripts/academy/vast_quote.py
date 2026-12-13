"""Inspect Vast capacity or save an Academy rental plan without starting a VM."""

import argparse
import json
import os
import re
from collections.abc import Iterable
from decimal import Decimal
from pathlib import Path

from venom_core.infrastructure.providers.vast.models import (
    OfferAssessment,
    WorkloadProfile,
    amount,
    now,
)
from venom_core.services.remote_training.lifecycle import atomic_json, file_lock
from venom_core.services.remote_training.paths import operator_path
from venom_core.services.training_experiments.remote_text_vast import VastTextRental
from venom_core.services.vast_environments.cli import ssh_profile
from venom_core.services.vast_environments.lifecycle import Environments
from venom_core.services.vast_environments.recipes import verify_template

_MIN_COMPUTE_CAP = 800


def _academy_profile(profile: WorkloadProfile) -> WorkloadProfile:
    return profile.model_copy(
        update={"min_compute_cap": max(_MIN_COMPUTE_CAP, profile.min_compute_cap)}
    )


def eligible_offers(
    rows: Iterable[OfferAssessment], profile: WorkloadProfile
) -> list[OfferAssessment]:
    """Filter the provider's estimates before selecting a dedicated Gemma VM."""
    selected = []
    for row in rows:
        offer = row.offer
        hourly, total = row.quote.hourly_usd, row.quote.total_usd
        cpu_ram, fraction = amount(offer.get("cpu_ram")), amount(offer.get("gpu_frac"))
        compute = amount(offer.get("compute_cap"))
        if (
            row.status != "eligible"
            or hourly is None
            or total is None
            or hourly <= 0
            or total <= 0
            or compute is None
            or compute < max(_MIN_COMPUTE_CAP, profile.min_compute_cap)
            or cpu_ram is None
            or fraction is None
            or cpu_ram * fraction < profile.min_cpu_ram_mb
        ):
            continue
        selected.append(row)
    return sorted(selected, key=lambda row: (row.quote.total_usd, row.offer["id"]))


def quote(profile: WorkloadProfile) -> dict:
    profile = _academy_profile(profile)
    with VastTextRental.from_settings()._service() as env:
        verify_template(env.client, profile)
        inventory = {
            "instances": len(env.client.instances()),
            "volumes": len(env.client.volumes()),
            "credit_usd": str(env.client.account()["credit"]),
        }
        offers = [
            {
                "offer": row.offer["id"],
                "gpu": row.offer.get("gpu_name"),
                "vram_mb": row.offer.get("gpu_ram"),
                "hourly_usd": str(row.quote.hourly_usd),
                "total_usd": str(row.quote.total_usd),
            }
            for row in eligible_offers(env.search(profile), profile)
        ]
    return {
        "at": now().isoformat(),
        "inventory": inventory,
        "profile": profile.model_dump(mode="json"),
        "offers": offers,
        "rented": False,
    }


def save_quote(profile: WorkloadProfile, output: Path) -> None:
    output = operator_path(output)
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with file_lock(output.with_suffix(output.suffix + ".lock")):
        if output.exists():
            prior = json.loads(output.read_bytes())
            if (
                not isinstance(prior, dict)
                or "plan_id" in prior
                or "binding" in prior
                or not isinstance(prior.get("offers"), list)
            ):
                raise ValueError("vast_quote_output_not_report")
        atomic_json(output, quote(profile))


def save_plan(
    env: Environments,
    profile: WorkloadProfile,
    output: Path,
    campaign_id: str,
    max_hourly: Decimal,
    max_total: Decimal,
    ssh_config_path: Path,
) -> dict:
    """Bind the least expensive suitable offer to a sealed local plan."""
    output = operator_path(output)
    profile = _academy_profile(profile)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,39}", campaign_id):
        raise ValueError("invalid_campaign_id")
    if not profile.vm_required or profile.mode != "inspect" or profile.upload_gb <= 0:
        raise ValueError("dedicated_vm_profile_required")
    if amount(max_hourly) in (None, Decimal(0)) or amount(max_total) in (
        None,
        Decimal(0),
    ):
        raise ValueError("invalid_rental_budget")
    ssh = ssh_profile(ssh_config_path)
    binding = {
        "campaign_id": campaign_id,
        "max_hourly_usd": format(max_hourly.normalize(), "f"),
        "max_total_usd": format(max_total.normalize(), "f"),
        "profile": profile.model_dump(mode="json"),
    }
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with file_lock(output.with_suffix(output.suffix + ".lock")):
        prior = json.loads(output.read_bytes()) if output.exists() else None
        if prior is not None:
            plan = env.journal.plan(prior["plan_id"])
            if (
                prior["binding"] != binding
                or prior["plan_sha256"] != plan.checksum
                or plan.ssh_identity_file
                != str(Path(ssh["identity_file"]).expanduser().resolve())
                or plan.ssh_known_hosts
                != str(Path(ssh["known_hosts"]).expanduser().resolve())
            ):
                raise ValueError("rental_plan_changed")
            if (
                plan.expires_at <= now()
                and env.journal.record(plan.plan_id).state == "planned"
            ):
                raise ValueError("rental_plan_expired")
            return prior

        available_credit = amount(env.client.account().get("credit"))
        if available_credit is None:
            raise ValueError("vast_credit_unavailable")
        price_cap = min(max_total, available_credit)
        candidates = eligible_offers(env.search(profile), profile)
        candidate = next(
            (
                row
                for row in candidates
                if row.quote.hourly_usd <= max_hourly
                and row.quote.total_usd <= price_cap
            ),
            None,
        )
        if candidate is None:
            raise ValueError("no_vast_offer_within_budget")

        def check_offer(assessment):
            if not eligible_offers([assessment], profile):
                raise ValueError("vast_offer_changed")

        plan = env.plan(
            profile,
            candidate.offer["id"],
            max_hourly,
            price_cap,
            Path(ssh["identity_file"]),
            Path(ssh["known_hosts"]),
            "destroy",
            check_offer=check_offer,
        )
        receipt = {
            "schema_version": 1,
            "binding": binding,
            "plan_id": plan.plan_id,
            "plan_sha256": plan.checksum,
            "expires_at": plan.expires_at.isoformat(),
            "offer": plan.assessment.offer["id"],
            "quote": plan.assessment.quote.model_dump(mode="json"),
            "rented": False,
        }
        atomic_json(output, receipt)
        return receipt


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--campaign-id")
    parser.add_argument("--max-hourly-usd", type=Decimal)
    parser.add_argument("--max-total-usd", type=Decimal)
    parser.add_argument("--ssh-profile", type=Path)
    args = parser.parse_args()
    profile = WorkloadProfile.model_validate_json(args.profile.read_bytes())
    selection = (
        args.campaign_id,
        args.max_hourly_usd,
        args.max_total_usd,
        args.ssh_profile,
    )
    if all(value is None for value in selection):
        save_quote(profile, args.output)
        return
    if any(value is None for value in selection):
        parser.error(
            "Planning requires a campaign, two price limits and an SSH profile."
        )
    with VastTextRental.from_settings()._service() as env:
        save_plan(env, profile, args.output, *selection)


if __name__ == "__main__":
    main()
