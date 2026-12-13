"""Exercise the actual Gemma controller and RPC client without networking or GPU."""

import json
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from scripts.academy import gemma_vast_campaign as campaign
from scripts.academy import gemma_vast_generate as generator
from venom_core.services.remote_training.transport import TransportError

MANIFEST = {"run_id": "test-gemma", "identity": {"limits": {"max_updates": 7}}}


class _Host:
    collection_reserve = 40

    def __init__(self):
        self.current = {
            "run_id": MANIFEST["run_id"],
            "attempt": 0,
            "stage": None,
            "status": "prepared",
        }
        self.starts = []
        self.collections = []
        self.lose_reply = False
        self.fail_stage = None
        self.seconds = 500

    def remaining(self):
        return self.seconds

    def work_remaining(self):
        if self.seconds <= self.collection_reserve:
            raise TimeoutError("vast_collection_reserve")
        return self.seconds - self.collection_reserve

    def request(self, action, payload):
        if action == "prepare":
            assert payload["manifest"] == MANIFEST
        elif action == "start":
            stage = payload["stage"]
            self.starts.append(stage)
            self.current.update(
                attempt=self.current["attempt"] + 1, stage=stage, status="running"
            )
            if self.lose_reply:
                raise TransportError("lost_response", retryable=True)
        elif action == "status":
            if (
                self.current["status"] == "running"
                and self.seconds > self.collection_reserve
            ):
                self.current["status"] = (
                    "failed"
                    if self.fail_stage == self.current["stage"]
                    else "succeeded"
                )
        elif action == "stop":
            self.current.update(status="stopped")
        else:
            raise AssertionError(action)
        return self.current.copy()


@pytest.fixture
def host(monkeypatch):
    fake = _Host()

    def collect(client, run, destination, *, attempt, include_checkpoint):
        assert include_checkpoint
        assert run == MANIFEST["run_id"]
        fake.collections.append(attempt)
        with ZipFile(destination, "w") as archive:
            archive.writestr(
                "payload/qualification.json", json.dumps({"fingerprint": "q"})
            )
            archive.writestr("payload/checkpoint/receipt.json", json.dumps({"step": 7}))

    def verify(path, *, expected_run_id, expected_identity):
        assert expected_run_id == MANIFEST["run_id"]
        assert expected_identity == MANIFEST["identity"]
        attempt = {"smoke": 1, "train": 2}[path.stem]
        status = (
            "succeeded" if attempt < fake.current["attempt"] else fake.current["status"]
        )
        return {
            "complete": status == "succeeded",
            "status": status,
            "supervisor": {"attempt": attempt},
        }

    monkeypatch.setattr(campaign.RemoteClient, "upload", Mock())
    monkeypatch.setattr(campaign.RemoteClient, "collect", collect)
    monkeypatch.setattr(campaign, "verify_result_bundle", verify)
    monkeypatch.setattr(campaign, "require_qualification", Mock())
    return fake


def _train(host, path):
    return campaign.train(host, MANIFEST, path / "bundle.zip", path)


def test_lost_start_reply_and_reentry_never_repeat_stage(host, tmp_path):
    host.lose_reply = True
    assert _train(host, tmp_path) == (2, {"step": 7})
    assert _train(host, tmp_path) == (2, {"step": 7})
    assert host.starts == ["smoke", "train"]
    assert host.collections == [1, 2]
    campaign.RemoteClient.upload.assert_called_once()


@pytest.mark.parametrize("stage", ["smoke", "train"])
def test_restart_after_submit_before_response(host, tmp_path, monkeypatch, stage):
    rpc = host.request

    def crash(action, payload):
        reply = rpc(action, payload)
        if action == "start" and payload["stage"] == stage:
            raise KeyboardInterrupt
        return reply

    monkeypatch.setattr(host, "request", crash)
    with pytest.raises(KeyboardInterrupt):
        _train(host, tmp_path)
    assert not (tmp_path / f"{stage}-start.json").exists()
    assert _train(host, tmp_path)[0] == 2
    assert host.starts == ["smoke", "train"]
    assert host.collections == [1, 2]


def test_refuse_unowned_or_unconfirmed_attempt(host, tmp_path):
    host.current.update(attempt=1, stage="smoke", status="succeeded")
    with pytest.raises(RuntimeError, match="run_id_already_used"):
        _train(host, tmp_path)
    host.current.update(attempt=0, stage=None, status="prepared")
    campaign.atomic_json(tmp_path / "smoke-intent.json", {})
    with pytest.raises(RuntimeError, match="unconfirmed_start"):
        _train(host, tmp_path)
    assert host.starts == []


def test_failed_stage_preserves_incomplete_archive(host, tmp_path):
    host.fail_stage = "train"
    with pytest.raises(ValueError, match="archive_incomplete"):
        _train(host, tmp_path)
    assert host.collections == [1, 2]
    assert (tmp_path / "train-incomplete.json").exists()
    assert not (tmp_path / "train-verified.json").exists()


def test_reserve_stops_active_attempt_and_downloads(host, tmp_path, monkeypatch):
    monkeypatch.setattr(campaign.time, "sleep", lambda _s: None)
    rpc = host.request

    def short(action, payload):
        reply = rpc(action, payload)
        if action == "start":
            host.seconds = host.collection_reserve
        return reply

    monkeypatch.setattr(host, "request", short)
    with pytest.raises(ValueError, match="archive_incomplete"):
        _train(host, tmp_path)
    assert host.starts == ["smoke"]
    assert host.current["status"] == "stopped"
    assert host.collections == [1]


def _rental(monkeypatch):
    vm = {
        "instance_id": 123,
        "commit": "abc",
        "python": "/venv/python",
        "repo": "/repo",
        "root": "/data",
    }
    rental = Mock()
    rental._plan.return_value = SimpleNamespace(finish_policy="destroy")
    rental.validate.return_value = {**vm, "cleanup_reserve_seconds": 180}
    rental.acquire.return_value = vm
    rental.ssh_prefix.return_value = ["ssh", "test"]
    rental.cleanup.return_value = {"state": "destroyed"}
    rental.cost.return_value = {
        "billing_status": "unavailable",
        "estimated_microusd": 44,
        "billed_microusd": None,
    }
    monkeypatch.setattr(campaign.VastTextRental, "from_settings", lambda: rental)
    monkeypatch.setattr(campaign, "validate", lambda *_a, **_k: MANIFEST)
    return rental


def _owned(tmp_path, rental, seconds):
    cfg = {
        "campaign_id": "alpha",
        "plan_id": "plan",
        "seconds": 720,
        "max_cost_microusd": 2000,
        "commit": "abc",
        "bundle": "input.zip",
    }
    owner = {
        "job_sha256": campaign.panel.fingerprint(cfg),
        "binding": {"campaign_id": "alpha", "plan_id": "plan"},
        "quote": rental.validate.return_value,
        "run_id": MANIFEST["run_id"],
        "deadline_unix": campaign.time.time() + seconds,
        "collection_reserve_seconds": 60,
    }
    campaign.atomic_json(tmp_path / "ownership.json", owner)
    return cfg


def test_recover_controller_with_shortened_deadline_then_cleanup(tmp_path, monkeypatch):
    rental = _rental(monkeypatch)
    cfg = _owned(tmp_path, rental, 380)
    events = []

    def train(host, *_a):
        assert 0 < host.work_remaining() <= 140
        events.append("train")
        (tmp_path / "train.zip").write_bytes(b"zip")
        return 2, {"step": 7}

    def collect(*_a):
        events.append("collect")
        (tmp_path / "generations.json").write_text("{}")

    def cleanup(**_kw):
        events.append("cleanup")
        return {"state": "destroyed"}

    def review(*_a):
        events.append("review")
        campaign.atomic_json(tmp_path / "comparison.json", {})

    def decision(*_a):
        events.append("decision")
        campaign.atomic_json(tmp_path / "decision.json", {})

    rental.cleanup.side_effect = cleanup
    for name, fn in [
        ("train", train),
        ("collect_dev", collect),
        ("review", review),
        ("_issue_decision", decision),
    ]:
        monkeypatch.setattr(campaign, name, fn)
    campaign.run(cfg, tmp_path, False)
    campaign.run(cfg, tmp_path, False)
    assert events == ["train", "collect", "cleanup", "review", "decision"]
    assert rental.validate.call_args.kwargs["max_seconds"] <= 380
    assert campaign.panel.read(tmp_path / "billing.json")["billed_microusd"] is None
    rental.acquire.assert_called_once()


def test_late_restart_cleanup_only(tmp_path, monkeypatch):
    rental = _rental(monkeypatch)
    cfg = _owned(tmp_path, rental, 175)
    with pytest.raises(TimeoutError, match="vast_cleanup_reserve"):
        campaign.run(cfg, tmp_path, False)
    rental.acquire.assert_not_called()
    rental.cleanup.assert_called_once()
    with pytest.raises(RuntimeError, match="remote_evidence_incomplete"):
        campaign.run(cfg, tmp_path, False)
    rental.cleanup.assert_called_once()


def test_mismatched_vm_never_opens_ssh(tmp_path, monkeypatch):
    rental = _rental(monkeypatch)
    cfg = _owned(tmp_path, rental, 410)
    rental.acquire.return_value["instance_id"] += 1
    with pytest.raises(RuntimeError, match="lease_changed"):
        campaign.run(cfg, tmp_path, False)
    rental.ssh_prefix.assert_not_called()


@pytest.fixture
def offline_generation(monkeypatch):
    # _resume_or_generate sets both in this test process.
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")


@pytest.mark.usefixtures("offline_generation")
@pytest.mark.parametrize("partial", [False, True])
def test_generation_recovery_only_reads_saved_evidence(tmp_path, monkeypatch, partial):
    path = tmp_path / "attempt" / "result" / "checkpoint"
    path.mkdir(parents=True)
    job = {"run_id": "gemma", "attempt": 2}
    ledger = Mock()
    monkeypatch.setattr(
        generator.RuntimeAdmission, "for_training_worker", lambda *_: ledger
    )

    def generate(_job, _host, _path, publish):
        data = {"base": [["test"]]}
        publish(data)
        if partial:
            raise TransportError("disconnected")
        return data

    monkeypatch.setattr(generator, "generate", generate)
    host = Mock()

    def send(payload):
        envelope = generator._resume_or_generate(
            payload, {"admission_db": "unused"}, path, "gemma"
        )
        if not payload.get("recover_only") and host.generate.call_count == 1:
            raise TransportError("lost")
        return envelope

    host.generate.side_effect = send
    if partial:
        with pytest.raises(RuntimeError, match="incomplete_remote_generations"):
            campaign._generation_reply(host, job, tmp_path)
        assert (
            campaign.panel.read(tmp_path / "generation-partial.json")["complete"]
            is False
        )
    else:
        assert campaign._generation_reply(host, job, tmp_path) == {"base": [["test"]]}
        assert campaign._generation_reply(host, job, tmp_path) == {"base": [["test"]]}
    assert host.generate.call_count == 2
    ledger.acquire.assert_called_once()
    ledger.acquire.return_value.release.assert_called_once()
    with pytest.raises(ValueError, match="campaign_evidence_changed"):
        campaign._generation_reply(host, {**job, "attempt": 3}, tmp_path)


def test_ssh_arguments_and_timeout_reserve(monkeypatch):
    host = campaign.Host(
        ["ssh", "vm"],
        {"python": "/venv/python", "repo": "/repo", "root": "/root-dir"},
        1000,
        90,
    )
    monkeypatch.setattr(campaign.time, "monotonic", lambda: 660)
    ssh = Mock(return_value=(0, b'{"ok":true,"result":{"attempt":1}}'))
    monkeypatch.setattr(campaign, "execute_ssh", ssh)
    assert host.request("start", {"run_id": "run", "stage": "smoke"}) == {"attempt": 1}
    argv, body, timeout, cap = ssh.call_args.args
    assert argv[:2] == ["ssh", "vm"]
    assert argv[-1].endswith("remote_training.remote --root /root-dir start")
    assert timeout == 90
    assert cap == campaign.MAX_RPC_BYTES
    assert json.loads(body)["timeout_seconds"] == 250
    ssh.return_value = (0, b"{}")
    host.generate({"recover_only": False})
    assert ssh.call_args.args[2] == 250
    host.generate({"recover_only": True})
    assert ssh.call_args.args[2] == 340


def test_repeated_disconnects_remain_same_training_attempt(host, tmp_path, monkeypatch):
    sleeps = []
    monkeypatch.setattr(campaign.time, "sleep", sleeps.append)
    dev = Mock(
        side_effect=[
            TransportError("lost", retryable=True),
            TransportError("lost", retryable=True),
            None,
        ]
    )
    monkeypatch.setattr(campaign, "collect_dev", dev)
    assert (
        campaign._collect_remote(host, MANIFEST, {"bundle": "input.zip"}, tmp_path) == 2
    )
    assert dev.call_count == 3
    assert sleeps == [1, 2]
    assert host.starts == ["smoke", "train"]
    assert host.collections == [1, 2]
    assert (
        campaign.panel.read(tmp_path / "transport-recovery-2.json")["run_id"]
        == MANIFEST["run_id"]
    )


@pytest.mark.parametrize(
    ("retryable", "time_left", "attempts"),
    [(True, 500, 3), (True, 1, 1), (False, 500, 1)],
)
def test_retry_limit_before_cleanup(
    host, tmp_path, monkeypatch, retryable, time_left, attempts
):
    monkeypatch.setattr(campaign.time, "sleep", lambda _s: None)
    host.seconds = time_left
    work = Mock(side_effect=TransportError("transport", retryable=retryable))
    monkeypatch.setattr(campaign, "train", work)
    with pytest.raises(TransportError):
        campaign._collect_remote(host, MANIFEST, {"bundle": "input.zip"}, tmp_path)
    assert work.call_count == attempts


def test_decision_is_local_bound_and_fails_closed_without_qualification(tmp_path):
    cfg = {"campaign_id": "alpha"}
    campaign.atomic_json(tmp_path / "comparison.json", {})
    campaign.atomic_json(tmp_path / "ownership.json", {"run_id": "current-run"})
    campaign._issue_decision(cfg, tmp_path)
    envelope = campaign.panel.read(tmp_path / "decision.json")
    assert envelope["campaign_id"] == "alpha"
    assert envelope["run_id"] == "current-run"
    assert envelope["job_sha256"] == campaign.panel.fingerprint(cfg)
    assert envelope["decision"]["status"] == "unresolved"
    assert envelope["decision"]["activation_authorized"] is False


def test_bound_review_is_reused_and_links_the_job(tmp_path, monkeypatch):
    from scripts.academy import gemma_campaign_decision as decision
    from scripts.academy import gemma_review_qualification as qualification

    binding = {"review_sha256": "a" * 64, "bundle_id": "b" * 64, "cost_usd": "0.02"}
    calibration = {"schema_version": 1, "evidence": {}}
    calibration_path = tmp_path / "qualification.json"
    rubric = tmp_path / "frozen.md"
    rubric.write_text("test")
    campaign.atomic_json(calibration_path, calibration)
    cfg = {
        "campaign_id": "alpha",
        "panel": "panel.json",
        "rubric": str(rubric),
        "review_usd": "0.2",
        "qualification": str(calibration_path),
        "qualification_sha256": campaign.sha256(calibration_path),
        "review_cache_root": str(tmp_path / "private-cache"),
    }
    packet = {"bundle_id": "b" * 64}
    (tmp_path / "blind").mkdir()
    campaign.atomic_json(tmp_path / "blind" / "reviewer.json", packet)
    campaign.atomic_json(tmp_path / "blind" / "key.json", {"mapping": {}})
    campaign.atomic_json(tmp_path / "ownership.json", {"run_id": "test-gemma"})
    monkeypatch.setattr(campaign, "validate", Mock())
    monkeypatch.setattr(campaign.panel, "prepare_blind", Mock())
    monkeypatch.setattr(campaign.panel, "compare", Mock(return_value=binding))
    monkeypatch.setattr(campaign.reviewer, "run", Mock())
    binder = Mock(return_value=binding)
    monkeypatch.setattr(qualification, "bind_review", binder)
    decide = Mock(return_value={"status": "unresolved"})
    monkeypatch.setattr(decision, "decide", decide)
    campaign.review(cfg, tmp_path)
    assert campaign.reviewer.run.call_args.kwargs == {
        "cache_root": tmp_path / "private-cache"
    }
    binder.assert_called_once_with(
        packet, rubric, tmp_path / "review", blind_key={"mapping": {}}
    )
    campaign._issue_decision(cfg, tmp_path)
    decide.assert_called_once_with(
        binding, "candidate", {**calibration, "campaign_review": binding}
    )
    campaign.atomic_json(calibration_path, {})
    with pytest.raises(ValueError, match="input_changed_qualification"):
        campaign._issue_decision(cfg, tmp_path)


def test_failed_transport_until_deadline_releases_and_never_reviews(
    tmp_path, monkeypatch
):
    rental = _rental(monkeypatch)
    cfg = _owned(tmp_path, rental, 490)
    monkeypatch.setattr(campaign.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        campaign, "train", Mock(side_effect=TransportError("lost", retryable=True))
    )
    monkeypatch.setattr(campaign, "review", Mock())
    with pytest.raises(TransportError):
        campaign.run(cfg, tmp_path, False)
    assert campaign.train.call_count == 3
    rental.cleanup.assert_called_once()
    campaign.review.assert_not_called()
    with pytest.raises(RuntimeError, match="remote_evidence_incomplete"):
        campaign.run(cfg, tmp_path, False)
    rental.acquire.assert_called_once()


def test_explicit_cleanup_never_enters_worker(tmp_path, monkeypatch):
    rental = _rental(monkeypatch)
    _owned(tmp_path, rental, 420)
    rental._receipt.return_value = {"instance_id": 123, "commit": "abc"}
    campaign.run({}, tmp_path, True)
    campaign.run({}, tmp_path, True)
    rental.acquire.assert_not_called()
    rental.cleanup.assert_called_once()
    assert (
        campaign.panel.read(tmp_path / "release-intent.json")["campaign_id"] == "alpha"
    )


def test_guard_runs_without_campaign_lock_and_confirms_exact_receipt(
    tmp_path, monkeypatch
):
    rental = _rental(monkeypatch)
    _owned(tmp_path, rental, 185)
    rental._receipt.return_value = {"instance_id": 123, "commit": "abc"}
    campaign.watchdog(tmp_path)
    rental.cleanup.assert_not_called()
    original = campaign.time.time()
    monkeypatch.setattr(campaign.time, "time", lambda: original + 6)
    with campaign.file_lock(tmp_path / "campaign.lock", blocking=False):
        campaign.watchdog(tmp_path)
        campaign.watchdog(tmp_path)
    rental.cleanup.assert_called_once_with(plan_id="plan", campaign_id="alpha")
    rental.acquire.assert_not_called()


def test_guard_refuses_other_machine(tmp_path, monkeypatch):
    rental = _rental(monkeypatch)
    _owned(tmp_path, rental, 175)
    rental._receipt.return_value = {"instance_id": 444, "commit": "abc"}
    with pytest.raises(ValueError, match="watchdog_binding_changed"):
        campaign.watchdog(tmp_path)
    rental.cleanup.assert_not_called()


def test_guard_recovers_after_qualification_before_transfer(tmp_path, monkeypatch):
    rental = _rental(monkeypatch)
    _owned(tmp_path, rental, 15)
    (tmp_path / "ownership.json").rename(tmp_path / "adoption.json")
    rental._receipt.return_value = {"instance_id": 123, "commit": "abc"}
    campaign.watchdog(tmp_path)
    rental.cleanup.assert_called_once_with(plan_id="plan", campaign_id="alpha")


def _prepared(monkeypatch):
    from scripts.academy import gemma_vast_lease as lease

    rental = _rental(monkeypatch)
    rental._plan.return_value.checksum = "d" * 64
    rental.journal.record.return_value = SimpleNamespace(instance_id=123)
    rental.qualify_prepared.return_value = {
        "campaign_id": "alpha",
        "instance_id": 123,
        "plan_sha256": "d" * 64,
    }
    pin = Mock()
    monkeypatch.setattr(lease, "_check_trust", pin)
    monkeypatch.setattr(lease, "_check_code", Mock())
    cfg = {
        "prepared_host": {
            "instance_id": 123,
            "repo": "/srv/venom",
            "python": "/venv/python",
            "root": "/srv/jobs",
            "sandbox_manifest": "/srv/checks.json",
            "known_hosts_sha256": "a" * 64,
        },
        "commit": "c" * 40,
        "plan_id": "plan",
        "campaign_id": "alpha",
        "plan_sha256": "d" * 64,
        "max_cost_microusd": 99999,
        "seconds": 700,
        "bundle": "input.zip",
    }
    return rental, cfg


def test_preflight_is_local_qualification_hands_no_credentials_to_worker(monkeypatch):
    from scripts.academy import gemma_vast_lease as lease

    rental, cfg = _prepared(monkeypatch)
    assert campaign.preflight(cfg)["state"] == "sandbox_qualification_required"
    rental.qualify_prepared.assert_not_called()
    rental.acquire.assert_not_called()
    rental.cleanup.assert_not_called()
    lease.qualify(rental, cfg, {"campaign_id": "alpha", "plan_id": "plan"})
    rental.qualify_prepared.assert_called_once_with(
        plan_id="plan",
        campaign_id="alpha",
        commit="c" * 40,
        python="/venv/python",
        root="/srv/jobs",
        repo="/srv/venom",
        sandbox_manifest="/srv/checks.json",
    )


@pytest.mark.parametrize(
    "mismatch", ["checksum", "instance", "finish", "malformed", "known_hosts"]
)
def test_prepared_identity_cannot_drift(monkeypatch, mismatch):
    rental, cfg = _prepared(monkeypatch)
    if mismatch == "checksum":
        cfg["plan_sha256"] = "0" * 64
    if mismatch == "instance":
        cfg["prepared_host"]["instance_id"] = 124
    if mismatch == "finish":
        rental._plan.return_value.finish_policy = "stop"
    if mismatch == "malformed":
        cfg["prepared_host"]["extra"] = "unexpected"
    if mismatch == "known_hosts":
        cfg["prepared_host"]["known_hosts_sha256"] = ""
    with pytest.raises(ValueError):
        campaign.preflight(cfg)
    rental.qualify_prepared.assert_not_called()


def test_prepared_start_uses_one_qualification_and_one_lease(tmp_path, monkeypatch):
    rental, cfg = _prepared(monkeypatch)
    rental.acquire.return_value["commit"] = cfg["commit"]
    rental.validate.return_value["commit"] = cfg["commit"]
    monkeypatch.setattr(
        campaign, "_collect_remote", Mock(side_effect=RuntimeError("test_abort"))
    )
    with pytest.raises(RuntimeError, match="test_abort"):
        campaign.run(cfg, tmp_path, False)
    rental.qualify_prepared.assert_called_once()
    rental.acquire.assert_called_once()
    rental.cleanup.assert_called_once()
    assert (
        campaign.panel.read(tmp_path / "ownership.json")["deadline_unix"]
        == campaign.panel.read(tmp_path / "adoption.json")["deadline_unix"]
    )


def test_host_key_must_match_local_pin_and_selected_endpoint(tmp_path, monkeypatch):
    from scripts.academy import gemma_vast_lease as lease

    identity = tmp_path / "identity"
    identity.write_text("test-only")
    identity.chmod(0o600)
    key = "ssh-ed25519 AAAAAAAAAAAAAAAAAAAA"
    (tmp_path / "identity.pub").write_text(key)
    known = tmp_path / ".ssh" / "known_hosts"
    known.parent.mkdir(mode=0o700)
    known.write_text("[example.org]:1922 " + key + "\n")
    plan = SimpleNamespace(
        ssh_identity_file=str(identity),
        ssh_known_hosts=str(known),
        ssh_fingerprint=lease.ssh_fingerprint(key),
    )
    record = SimpleNamespace(instance={})
    monkeypatch.setattr(
        lease, "ssh_args", lambda *_: ["ssh", "-p", "1922", "root@example.org"]
    )
    import hashlib

    digest = hashlib.sha256(known.read_bytes()).hexdigest()
    lease._check_trust(plan, record, digest)
    known.chmod(0o666)
    with pytest.raises(ValueError, match="prepared_host_key_mismatch"):
        lease._check_trust(plan, record, digest)
    known.chmod(0o600)
    with pytest.raises(ValueError, match="prepared_host_key_mismatch"):
        lease._check_trust(plan, record, "b" * 64)
    monkeypatch.setattr(
        lease, "ssh_args", lambda *_: ["ssh", "-p", "2222", "root@example.org"]
    )
    with pytest.raises(ValueError, match="prepared_host_key_missing"):
        lease._check_trust(plan, record, lease._known_hosts_digest(known))


@pytest.mark.parametrize(
    "seconds,reserve", [(181, 1), (190, 11), (300, True), (360, 0)]
)
def test_reserve_must_leave_time_for_work_before_adoption(seconds, reserve):
    with pytest.raises(ValueError, match="collection_reserve_invalid"):
        campaign._collection_reserve(
            {"seconds": seconds, "collection_reserve_seconds": reserve}, 180
        )


@pytest.mark.parametrize("initial", ["pending", "unavailable", "partial"])
def test_refresh_only_after_confirmed_cleanup(initial, tmp_path, monkeypatch):
    rental = _rental(monkeypatch)
    _owned(tmp_path, rental, 185)
    binding = {"plan_id": "plan", "campaign_id": "alpha"}
    rental.cost.return_value["billing_status"] = initial
    with pytest.raises(ValueError, match="confirmed_cleanup_required"):
        campaign.refresh_billing(tmp_path)
    rental.cleanup.assert_not_called()
    rental.cost.assert_not_called()
    campaign.release(rental, binding, tmp_path)
    rental.cost.side_effect = [
        {"billing_status": "provisional", "billed_microusd": 41},
        {"billing_status": "provisional", "billed_microusd": 57},
    ]
    campaign.refresh_billing(tmp_path)
    assert campaign.panel.read(tmp_path / "billing.json")["billed_microusd"] == 41
    campaign.watchdog(tmp_path, cleanup_only=True)
    campaign.refresh_billing(tmp_path)
    assert campaign.panel.read(tmp_path / "billing.json")["billed_microusd"] == 57
    assert rental.cost.call_count == 3
    rental.cleanup.assert_called_once_with(**binding)
    rental.acquire.assert_not_called()


def test_status_timeout_uses_work_budget_then_stops_and_collects(tmp_path, monkeypatch):
    host = campaign.Host(
        ["ssh", "vm"],
        {"python": "/venv/python", "repo": "/repo", "root": "/data"},
        60,
        40,
    )
    elapsed = 0
    actions = []
    stopped = False

    def ssh(argv, _raw, timeout, _limit):
        nonlocal elapsed, stopped
        action = argv[-1].split()[-1]
        actions.append((action, timeout))
        if elapsed < 20:
            elapsed += min(7, timeout)
            raise TransportError("timeout", retryable=True)
        if action == "stop":
            stopped = True
        status = {
            "run_id": "test",
            "stage": "train",
            "attempt": 2,
            "status": "stopped" if stopped else "running",
        }
        return 0, json.dumps({"ok": True, "result": status}).encode()

    monkeypatch.setattr(campaign.time, "monotonic", lambda: elapsed)
    monkeypatch.setattr(campaign.time, "sleep", lambda _s: None)
    monkeypatch.setattr(campaign, "execute_ssh", ssh)
    client = campaign.RemoteClient(host, attempts=3)
    result = campaign._observe(host, client, "test", "train", 2, tmp_path)
    assert actions[:3] == [("status", 20), ("status", 13), ("status", 6)]
    assert [a for a, _ in actions[3:]] == ["status", "stop", "status"]
    assert result["status"] == "stopped"
    host.request("collect", {})
    assert actions[-1] == ("collect", 40)


def test_rpc_size_checked_before_intent_even_with_large_receipt(tmp_path):
    host = Mock()
    with pytest.raises(ValueError, match="rpc_size"):
        campaign._generation_reply(
            host, {"receipt": {"data": "x" * campaign.MAX_RPC_BYTES}}, tmp_path
        )
    assert not (tmp_path / "generation-intent.json").exists()
    host.generate.assert_not_called()


def test_validate_accounts_for_ascii_escaping_before_adoption(tmp_path, monkeypatch):
    cfg = dict(
        seconds=500,
        remote_release=True,
        destroy_after_collection=True,
        system="test",
        context=2048,
        max_new_tokens=8,
        seed=1,
    )
    for name in campaign._inputs(cfg):
        path = tmp_path / name
        path.write_text("test")
        cfg[name] = str(path)
        cfg[name + "_sha256"] = campaign.sha256(path)
    model = {"model": campaign.MODEL, "revision": campaign.REVISION}
    monkeypatch.setattr(
        campaign,
        "verify_bundle",
        lambda *_: {"run_id": "test", "kind": "input", "identity": model},
    )
    monkeypatch.setattr(
        campaign.panel,
        "read",
        lambda *_: {**model, "files": dict.fromkeys(campaign.panel._WEIGHTS)},
    )
    cases = [
        {"turns": ["ą" * 1024] * 4, "criteria": ["expected"] * 4} for _ in range(96)
    ]
    monkeypatch.setattr(campaign.panel, "read_panel", lambda *_: (cases, "hash"))
    with pytest.raises(ValueError, match="rpc_size"):
        campaign.validate(cfg, require_review=False)
    del cases[1:]
    assert campaign.validate(cfg, require_review=False)["run_id"] == "test"


@pytest.mark.usefixtures("offline_generation")
def test_recover_chunks_without_rewriting_prefix_or_using_gpu(tmp_path, monkeypatch):
    path = tmp_path / "attempt" / "result" / "checkpoint"
    path.mkdir(parents=True)
    ledger = Mock()
    monkeypatch.setattr(
        generator.RuntimeAdmission, "for_training_worker", lambda *_: ledger
    )

    def generate(_job, _host, _path, publish):
        data = {"gpu": "fake"}
        for arm in ("base", "candidate"):
            data[arm] = []
            for index in range(3):
                data[arm].append([f"{arm}-{index}"])
                publish(data)
        raise TransportError("interrupted")

    monkeypatch.setattr(generator, "generate", generate)
    host = {"admission_db": "unused"}
    job = {"run_id": "test", "attempt": 2}
    with pytest.raises(TransportError):
        generator._resume_or_generate(job, host, path, "test")
    parts = path.parents[1] / "gemma-dev.parts"
    assert len(list(parts.glob("*.json"))) == 7
    row = campaign.panel.read(parts / "candidate-0002.json")["data"]
    assert row == {"arm": "candidate", "index": 2, "turns": ["candidate-2"]}
    reply = generator._resume_or_generate(
        {**job, "recover_only": True}, host, path, "test"
    )
    assert reply["complete"] is False
    assert reply["data"]["candidate"] == [
        ["candidate-0"],
        ["candidate-1"],
        ["candidate-2"],
    ]
    with pytest.raises(ValueError, match="already_started"):
        generator._resume_or_generate(job, host, path, "test")
    (parts / "candidate-0001.json").unlink()
    with pytest.raises(ValueError, match="evidence_mismatch"):
        generator._resume_or_generate({**job, "recover_only": True}, host, path, "test")
    ledger.acquire.assert_called_once()


def test_adoption_watchdog_rejects_another_plan_without_qualification(
    tmp_path, monkeypatch
):
    rental, cfg = _prepared(monkeypatch)
    binding = {key: cfg[key] for key in ("plan_id", "campaign_id")}
    campaign._adopt(rental, cfg, binding, tmp_path, campaign.time.time() + 400)
    rental._plan.return_value.checksum = "e" * 64
    with pytest.raises(ValueError, match="watchdog_binding_changed"):
        campaign.watchdog(tmp_path, cleanup_only=True)
    rental.qualify_prepared.assert_not_called()
    rental.cleanup.assert_not_called()


@pytest.mark.parametrize("existing", [False, True])
def test_expired_work_budget_only_allows_read_only_recovery(
    tmp_path, monkeypatch, existing
):
    from venom_core.services.remote_training.lifecycle import JobStore
    from venom_core.services.remote_training.remote import response

    store = JobStore(tmp_path)
    run = MANIFEST["run_id"]
    directory = store.directory(run)
    if existing:
        state = store.prepare(MANIFEST)
        state.update(attempt=1, stage="smoke", status="stopped")
        campaign.atomic_json(directory / "state.json", state)
    host = campaign.Host(
        ["ssh", "vm"],
        {"python": "/venv/python", "repo": "/repo", "root": "/data"},
        40,
        40,
    )
    monkeypatch.setattr(campaign.time, "monotonic", lambda: 0)

    def dispatch(argv, raw, timeout, _limit):
        action = argv[-1].split()[-1]
        assert action == "status"
        assert timeout < 40
        return 0, json.dumps(response(store, action, json.loads(raw))).encode()

    ssh = Mock(side_effect=dispatch)
    monkeypatch.setattr(campaign, "execute_ssh", ssh)
    client = campaign.RemoteClient(host)
    if existing:
        recovered = campaign._observe_rpc(host, client, run, manifest=MANIFEST)
        assert recovered["attempt"] == 1
        assert recovered["status"] == "stopped"
        with pytest.raises(ValueError, match="run_identity_changed"):
            campaign._observe_rpc(host, client, run, manifest={**MANIFEST, "other": 1})
        assert ssh.call_count == 2
    else:
        with pytest.raises(TransportError, match="remote_training_operation_failed"):
            campaign._observe_rpc(host, client, run, manifest=MANIFEST)
        assert not directory.exists()
        ssh.assert_called_once()
    for action in ("upload", "start", "prepare"):
        with pytest.raises(TimeoutError, match="vast_collection_reserve"):
            host.request(action, {})


@pytest.mark.usefixtures("offline_generation")
def test_refused_gpu_lease_leaves_no_parts(tmp_path, monkeypatch):
    path = tmp_path / "attempt" / "result" / "checkpoint"
    path.mkdir(parents=True)
    ledger = Mock()
    ledger.acquire.side_effect = RuntimeError("runtime_busy")
    monkeypatch.setattr(
        generator.RuntimeAdmission, "for_training_worker", lambda *_: ledger
    )
    host = {"admission_db": "unused"}
    job = {"run_id": "test", "attempt": 2}
    with pytest.raises(RuntimeError, match="runtime_busy"):
        generator._resume_or_generate(job, host, path, "test")
    assert not (path.parents[1] / "gemma-dev.parts").exists()
    ledger.acquire.side_effect = None
    monkeypatch.setattr(generator, "generate", Mock(return_value={"base": []}))
    assert generator._resume_or_generate(job, host, path, "test")["complete"] is True
    ledger.acquire.return_value.release.assert_called_once()


def test_numeric_fragment_order_past_four_digits(tmp_path):
    parts = [tmp_path / f"base-{index:04d}.json" for index in (10000, 9999, 1001)]
    assert [p.name for p in sorted(parts, key=generator._part_index)] == [
        "base-1001.json",
        "base-9999.json",
        "base-10000.json",
    ]
    with pytest.raises(ValueError, match="evidence_mismatch"):
        generator._part_index(tmp_path / "base-not-a-number.json")


@pytest.mark.parametrize("previous", [0, 41])
def test_failed_billing_refresh_keeps_amount_and_can_later_revise_it(
    previous, tmp_path, monkeypatch
):
    rental = _rental(monkeypatch)
    _owned(tmp_path, rental, 185)
    binding = {"plan_id": "plan", "campaign_id": "alpha"}
    prior = {"billing_status": "provisional", "billed_microusd": previous}
    failure = {"billing_status": "unavailable", "billed_microusd": None}
    revision = {"billing_status": "provisional", "billed_microusd": 59}
    rental.cost.side_effect = [prior, failure, revision]
    campaign.release(rental, binding, tmp_path)
    campaign.refresh_billing(tmp_path)
    assert campaign.panel.read(tmp_path / "billing.json") == prior
    retry = campaign.panel.read(tmp_path / "billing-last-failed.json")
    assert retry["binding"] == binding
    assert retry["result"] == failure
    campaign.refresh_billing(tmp_path)
    assert campaign.panel.read(tmp_path / "billing.json") == revision
    rental.cleanup.assert_called_once_with(**binding)


def _saved_turns(arm, questions, failure):
    turns = [{"user": user, "answer": arm, "cutoff": False} for user in questions]
    if failure == "wrong_question":
        turns[1]["user"] = "other"
    if failure == "short_turns":
        turns.pop()
    if failure == "missing_answer":
        turns[0].pop("answer")
    return turns


@pytest.mark.parametrize("bad_arm", ["base", "candidate"])
@pytest.mark.parametrize(
    "failure", [None, "last", "gap", "wrong_question", "short_turns", "missing_answer"]
)
def test_recover_pinned_dialogues_after_last_snapshot(
    tmp_path, monkeypatch, bad_arm, failure
):
    path = tmp_path / "attempt" / "result" / "checkpoint"
    path.mkdir(parents=True)
    parts = path.parents[1] / "gemma-dev.parts"
    parts.mkdir()
    job = {
        "run_id": "test",
        "attempt": 2,
        "questions": [["A", "B"], ["C", "D"], ["E", "F"]],
    }
    digest = campaign.panel.fingerprint(job)
    data = {"gpu": "fake"}
    for arm in ("base", "candidate"):
        data[arm] = []
        for index, questions in enumerate(job["questions"]):
            issue = failure if arm == bad_arm and index == 1 else None
            data[arm].append(_saved_turns(arm, questions, issue))
            generator._snapshot(parts, digest, data)
    if failure in ("gap", "last"):
        index = 1 if failure == "gap" else 2
        (parts / f"{bad_arm}-{index:04d}.json").unlink()
    never_acquire = Mock(side_effect=AssertionError("unexpected GPU lease"))
    monkeypatch.setattr(
        generator.RuntimeAdmission, "for_training_worker", never_acquire
    )
    recovered = generator._resume_or_generate(
        {**job, "recover_only": True}, {}, path, "test"
    )
    assert recovered["complete"] is (failure is None)
    if failure is None:
        assert recovered["data"] == data
        host = Mock()
        host.generate.side_effect = [TransportError("interrupted"), recovered]
        assert campaign._generation_reply(host, job, tmp_path) == data
        assert host.generate.call_args.args[0]["recover_only"] is True
    never_acquire.assert_not_called()
