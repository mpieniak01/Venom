"""Testy jednostkowe dla CodingBenchmarkService."""

from __future__ import annotations

import json
import threading
from unittest.mock import MagicMock, patch

import pytest

from venom_core.services.benchmark_coding import (
    CodingBenchmarkRun,
    CodingBenchmarkService,
    CodingJobState,
    CodingRunConfig,
    _enrich_job_dict,
    _is_valid_run_id,
    _parse_scheduler_state,
    _safe_float,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def service(tmp_path):
    """Fixture: CodingBenchmarkService z tymczasowym katalogiem."""
    return CodingBenchmarkService(storage_dir=str(tmp_path / "coding_benchmarks"))


@pytest.fixture
def scheduler_state_file(tmp_path):
    """Fixture: przykładowy scheduler_state.json."""
    state = {
        "meta": {"models": ["llama3:latest"], "tasks": ["python_sanity"]},
        "jobs": [
            {
                "id": "job-0001",
                "model": "llama3:latest",
                "mode": "single",
                "task": "python_sanity",
                "role": "main",
                "status": "completed",
                "created_at": "2024-01-01T00:00:00+00:00",
                "started_at": "2024-01-01T00:00:01+00:00",
                "finished_at": "2024-01-01T00:01:00+00:00",
                "rc": 0,
                "artifact": None,
                "output": None,
            },
            {
                "id": "job-0002",
                "model": "llama3:latest",
                "mode": "loop",
                "task": "python_complex_bugfix",
                "role": "main",
                "status": "failed",
                "created_at": "2024-01-01T00:01:00+00:00",
                "started_at": "2024-01-01T00:01:01+00:00",
                "finished_at": "2024-01-01T00:02:30+00:00",
                "rc": 2,
                "artifact": None,
                "output": None,
            },
        ],
    }
    path = tmp_path / "scheduler_state.json"
    path.write_text(json.dumps(state), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Testy pomocnicze
# ---------------------------------------------------------------------------


def test_is_valid_run_id_valid():
    """Test walidacji poprawnego UUID run_id."""
    import uuid

    valid_id = str(uuid.uuid4())
    assert _is_valid_run_id(valid_id) is True


def test_is_valid_run_id_invalid():
    """Test walidacji niepoprawnego run_id."""
    assert _is_valid_run_id("../../etc/passwd") is False
    assert _is_valid_run_id("not-a-uuid") is False
    assert _is_valid_run_id("") is False


def test_safe_float():
    """Test konwersji wartości na float."""
    assert _safe_float(1.5) == pytest.approx(1.5)
    assert _safe_float(3) == pytest.approx(3.0)
    assert _safe_float(None) is None
    assert _safe_float("bad") is None


def test_parse_scheduler_state(scheduler_state_file):
    """Test parsowania pliku scheduler_state.json."""
    jobs = _parse_scheduler_state(scheduler_state_file)
    assert len(jobs) == 2
    assert jobs[0].id == "job-0001"
    assert jobs[0].status == "completed"
    assert jobs[0].rc == 0
    assert jobs[1].id == "job-0002"
    assert jobs[1].status == "failed"


def test_parse_scheduler_state_missing_file(tmp_path):
    """Test parsowania brakującego pliku - zwraca pustą listę."""
    jobs = _parse_scheduler_state(tmp_path / "nonexistent.json")
    assert jobs == []


# ---------------------------------------------------------------------------
# Testy CodingBenchmarkService
# ---------------------------------------------------------------------------


def test_service_initialization(service):
    """Test inicjalizacji serwisu."""
    assert service is not None
    assert service.storage_dir.exists()
    assert service._runs == {}


def test_start_run_creates_entry(service):
    """Test uruchomienia benchmarku - tworzy wpis w _runs."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id = service.start_run(
            models=["llama3:latest"],
            tasks=["python_sanity"],
        )
    assert run_id in service._runs
    run = service._runs[run_id]
    assert run.config.models == ["llama3:latest"]
    assert run.config.tasks == ["python_sanity"]
    assert run.status == "pending"


def test_start_run_persists_meta(service):
    """Test uruchomienia - metadane są zapisywane na dysk."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id = service.start_run(
            models=["llama3:latest"],
            tasks=["python_sanity"],
        )
    meta_file = service._meta_file(run_id)
    assert meta_file.exists()
    data = json.loads(meta_file.read_text(encoding="utf-8"))
    assert data["run_id"] == run_id


def test_start_run_empty_models_raises(service):
    """Test walidacji: pusta lista modeli."""
    with pytest.raises(ValueError, match="Lista modeli nie może być pusta"):
        service.start_run(models=[], tasks=["python_sanity"])


def test_start_run_invalid_task_raises(service):
    """Test walidacji: nieznane zadanie."""
    with pytest.raises(ValueError, match="Nieznane zadania"):
        service.start_run(models=["llama3:latest"], tasks=["invalid_task"])


def test_get_run_status_returns_dict(service):
    """Test pobierania statusu istniejącego run."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id = service.start_run(
            models=["llama3:latest"],
            tasks=["python_sanity"],
        )
    status = service.get_run_status(run_id)
    assert status is not None
    assert status["run_id"] == run_id
    assert "config" in status
    assert "summary" in status


def test_get_run_status_not_found(service):
    """Test pobierania statusu nieistniejącego run."""
    import uuid

    result = service.get_run_status(str(uuid.uuid4()))
    assert result is None


def test_get_run_status_invalid_id(service):
    """Test pobierania statusu z path traversal ID."""
    result = service.get_run_status("../../etc/passwd")
    assert result is None


def test_list_runs(service):
    """Test listowania run."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id1 = service.start_run(models=["m1"], tasks=["python_sanity"])
        run_id2 = service.start_run(models=["m2"], tasks=["python_simple"])
    runs = service.list_runs(limit=10)
    assert len(runs) == 2
    ids = [r["run_id"] for r in runs]
    assert run_id1 in ids
    assert run_id2 in ids


def test_list_runs_limit(service):
    """Test limitu na liście run."""
    with patch.object(service, "_run_scheduler_thread"):
        for _ in range(5):
            service.start_run(models=["m1"], tasks=["python_sanity"])
    runs = service.list_runs(limit=3)
    assert len(runs) == 3


def test_delete_run(service):
    """Test usuwania run."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id = service.start_run(models=["m1"], tasks=["python_sanity"])
    assert service.delete_run(run_id) is True
    assert service.get_run_status(run_id) is None


def test_deleted_coding_run_is_not_restored_after_queue_failure(service):
    from venom_core.services.runtime_admission import RuntimeAdmissionError

    scheduled = threading.Event()
    with patch.object(service, "_schedule_run", side_effect=lambda _: scheduled.set()):
        run_id = service.start_run(models=["m1"], tasks=["python_sanity"])
        assert scheduled.wait(timeout=5)
    run = service._runs[run_id]
    assert service.delete_run(run_id)
    with patch.object(
        service,
        "_run_scheduler_thread",
        side_effect=RuntimeAdmissionError("runtime_queue_timeout"),
    ):
        service._schedule_run(run)

    assert service.get_run_status(run_id) is None
    assert not service._run_dir(run_id).exists()


def test_delete_run_not_found(service):
    """Test usuwania nieistniejącego run."""
    import uuid

    assert service.delete_run(str(uuid.uuid4())) is False


def test_delete_run_invalid_id(service):
    """Test usuwania z path traversal ID - odrzucone."""
    assert service.delete_run("../../etc/passwd") is False


def test_clear_all_runs(service):
    """Test czyszczenia wszystkich run."""
    with patch.object(service, "_run_scheduler_thread"):
        service.start_run(models=["m1"], tasks=["python_sanity"])
        service.start_run(models=["m2"], tasks=["python_sanity"])
    count = service.clear_all_runs()
    assert count == 2
    assert service.list_runs() == []


def test_to_summary_dict(service):
    """Test generowania podsumowania run."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id = service.start_run(models=["m1"], tasks=["python_sanity"])
    status = service.get_run_status(run_id)
    summary = status["summary"]
    assert "total_jobs" in summary
    assert "completed" in summary
    assert "failed" in summary
    assert "success_rate" in summary


def test_build_scheduler_command(service):
    """Test budowania komendy schedulera."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id = service.start_run(
            models=["llama3:latest"],
            tasks=["python_sanity", "python_simple"],
            loop_task="python_complex_bugfix",
            timeout=120,
            stop_on_failure=True,
        )
    run = service._runs[run_id]
    cmd = service._build_scheduler_command(run)
    assert "--models" in cmd
    assert "llama3:latest" in cmd
    assert "--tasks" in cmd
    assert "python_sanity,python_simple" in cmd
    assert "--stop-on-failure" in cmd
    assert "--timeout" in cmd
    assert "120" in cmd


def test_scheduler_thread_success(service, tmp_path):
    """Test wątku schedulera - sukces."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id = service.start_run(models=["m1"], tasks=["python_sanity"])

    # Zasymuluj sukces schedulera
    run = service._runs[run_id]
    run.status = "running"

    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.communicate.return_value = ("", "")

    with patch("subprocess.Popen", return_value=mock_proc):
        service._run_scheduler_thread(run_id)

    assert run.status == "completed"
    assert run.finished_at is not None


def test_scheduler_thread_failure(service):
    """Test wątku schedulera - niepowodzenie."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id = service.start_run(models=["m1"], tasks=["python_sanity"])

    run = service._runs[run_id]

    mock_proc = MagicMock()
    mock_proc.returncode = 1
    mock_proc.communicate.return_value = ("", "Error message")

    with patch("subprocess.Popen", return_value=mock_proc):
        service._run_scheduler_thread(run_id)

    assert run.status == "failed"
    assert run.error_message is not None


def test_scheduler_thread_marks_completed_with_failures_when_queue_finished(service):
    """Run z domkniętą kolejką i błędnymi jobami powinien być częściowo udany."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id = service.start_run(models=["m1", "m2"], tasks=["python_sanity"])

    state = {
        "meta": {},
        "jobs": [
            {
                "id": "job-0001",
                "model": "m1",
                "mode": "single",
                "task": "python_sanity",
                "role": "main",
                "status": "completed",
                "created_at": "2024-01-01T00:00:00+00:00",
                "started_at": "2024-01-01T00:00:01+00:00",
                "finished_at": "2024-01-01T00:00:10+00:00",
                "rc": 0,
                "artifact": None,
                "output": None,
            },
            {
                "id": "job-0002",
                "model": "m2",
                "mode": "single",
                "task": "python_sanity",
                "role": "main",
                "status": "failed",
                "created_at": "2024-01-01T00:00:10+00:00",
                "started_at": "2024-01-01T00:00:11+00:00",
                "finished_at": "2024-01-01T00:00:20+00:00",
                "rc": 2,
                "artifact": None,
                "output": "boom",
            },
        ],
    }
    service._state_file(run_id).write_text(json.dumps(state), encoding="utf-8")

    mock_proc = MagicMock()
    mock_proc.returncode = 2
    mock_proc.communicate.return_value = ("", "failed job")

    with patch("subprocess.Popen", return_value=mock_proc):
        service._run_scheduler_thread(run_id)

    run = service._runs[run_id]
    status = service.get_run_status(run_id)
    assert run.status == "completed_with_failures"
    assert status is not None
    assert status["summary"]["queue_finished"] is True
    assert status["summary"]["failed"] == 1


def test_scheduler_thread_keeps_failed_when_queue_not_finished(service):
    """Run z niedomkniętą kolejką pozostaje failed dla błędu krytycznego."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id = service.start_run(models=["m1"], tasks=["python_sanity"])

    state = {
        "meta": {},
        "jobs": [
            {
                "id": "job-0001",
                "model": "m1",
                "mode": "single",
                "task": "python_sanity",
                "role": "main",
                "status": "running",
                "created_at": "2024-01-01T00:00:00+00:00",
                "started_at": "2024-01-01T00:00:01+00:00",
                "finished_at": None,
                "rc": None,
                "artifact": None,
                "output": None,
            }
        ],
    }
    service._state_file(run_id).write_text(json.dumps(state), encoding="utf-8")

    mock_proc = MagicMock()
    mock_proc.returncode = 2
    mock_proc.communicate.return_value = ("", "scheduler interrupted")

    with patch("subprocess.Popen", return_value=mock_proc):
        service._run_scheduler_thread(run_id)

    run = service._runs[run_id]
    status = service.get_run_status(run_id)
    assert run.status == "failed"
    assert status is not None
    assert status["summary"]["queue_finished"] is False


def test_delete_run_stops_active_process(service):
    """Test że delete_run kończy aktywny proces benchmarku."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id = service.start_run(models=["m1"], tasks=["python_sanity"])

    mock_proc = MagicMock()
    mock_proc.poll.return_value = None
    service._active_procs[run_id] = mock_proc

    assert service.delete_run(run_id) is True
    mock_proc.terminate.assert_called_once()
    mock_proc.wait.assert_called()
    assert run_id not in service._active_procs


def test_clear_all_runs_stops_active_processes(service):
    """Test że clear_all_runs kończy wszystkie aktywne procesy benchmarku."""
    with patch.object(service, "_run_scheduler_thread"):
        run_id_1 = service.start_run(models=["m1"], tasks=["python_sanity"])
        run_id_2 = service.start_run(models=["m2"], tasks=["python_simple"])

    mock_proc_1 = MagicMock()
    mock_proc_1.poll.return_value = None
    mock_proc_2 = MagicMock()
    mock_proc_2.poll.return_value = None
    service._active_procs[run_id_1] = mock_proc_1
    service._active_procs[run_id_2] = mock_proc_2

    assert service.clear_all_runs() == 2
    mock_proc_1.terminate.assert_called_once()
    mock_proc_2.terminate.assert_called_once()
    assert service._active_procs == {}


def test_load_persisted_runs(tmp_path):
    """Test wczytywania run z dysku przy starcie serwisu."""
    storage = tmp_path / "storage"
    # Najpierw stwórz run i zapisz metadane
    svc = CodingBenchmarkService(storage_dir=str(storage))
    with patch.object(svc, "_run_scheduler_thread"):
        run_id = svc.start_run(models=["m1"], tasks=["python_sanity"])
    # Oznacz jako completed
    svc._runs[run_id].status = "completed"
    svc._persist_meta(svc._runs[run_id])

    # Stwórz nowy serwis - powinien załadować z dysku
    svc2 = CodingBenchmarkService(storage_dir=str(storage))
    assert run_id in svc2._runs
    assert svc2._runs[run_id].status == "completed"


def test_enrich_job_dict_reads_request_wall_seconds(tmp_path):
    """Test _enrich_job_dict poprawnie wczytuje request_wall_seconds z artefaktu."""
    import json as _json

    from venom_core.services.benchmark_coding import CodingJobState

    artifact_file = tmp_path / "artifact.json"
    artifact_data = {
        "timing": {
            "warmup_seconds": 1.0,
            "coding_seconds": 2.5,
            "request_wall_seconds": 3.1,
            "total_seconds": 6.6,
        },
        "passed": True,
        "error": None,
    }
    artifact_file.write_text(_json.dumps(artifact_data), encoding="utf-8")

    job = CodingJobState(
        id="j1",
        model="m1",
        mode="ollama",
        task="python_complex",
        artifact=str(artifact_file),
    )
    result = _enrich_job_dict(job)

    assert result["request_wall_seconds"] == 3.1
    assert result["warmup_seconds"] == 1.0
    assert result["passed"] is True


def test_run_dir_raises_for_invalid_run_id(service):
    """Test _run_dir rzuca ValueError dla nieprawidłowego run_id."""
    with pytest.raises(ValueError, match="Invalid run_id"):
        service._run_dir("../../etc/passwd")


def test_run_dir_raises_for_path_traversal(service, tmp_path):
    """Test _run_dir rzuca ValueError gdy ścieżka wychodzi poza storage_dir."""
    import uuid

    valid_looking_id = str(uuid.uuid4())
    # Patch resolve so run_dir escapes storage_root
    from pathlib import Path

    original_resolve = Path.resolve

    call_count = {"n": 0}

    def patched_resolve(self):  # type: ignore[override]
        call_count["n"] += 1
        if call_count["n"] == 2:  # second call = run_dir.resolve()
            return Path("/tmp/escaped_path")
        return original_resolve(self)

    with patch.object(Path, "resolve", patched_resolve):
        with pytest.raises(ValueError, match="escapes storage directory"):
            service._run_dir(valid_looking_id)


def _make_run_with_jobs(
    *, status: str, jobs: list[CodingJobState]
) -> CodingBenchmarkRun:
    cfg = CodingRunConfig(
        models=["m1"],
        tasks=["python_sanity"],
        loop_task="",
        first_sieve_task="",
        timeout=180,
        max_rounds=1,
        endpoint="http://127.0.0.1:11434",
        stop_on_failure=False,
        options={},
        model_timeout_overrides={},
    )
    return CodingBenchmarkRun(
        run_id="95a79713-1d83-439b-b307-5bef744950d0",
        config=cfg,
        status=status,
        jobs=jobs,
        created_at="2024-01-01T00:00:00+00:00",
    )


def test_normalize_loaded_run_status_handles_invalid_status(service):
    """Nieznany status po restarcie powinien zostać zmapowany na failed."""
    run = _make_run_with_jobs(status="unknown", jobs=[])
    service._normalize_loaded_run_status(run)
    assert run.status == "failed"
    assert run.error_message == "Nieznany status run po restarcie serwisu."


def test_normalize_loaded_run_status_running_queue_finished_becomes_completed(service):
    """Run 'running' z domkniętą kolejką powinien zostać domknięty do completed."""
    run = _make_run_with_jobs(
        status="running",
        jobs=[
            CodingJobState(
                id="job-1",
                model="m1",
                mode="single",
                task="python_sanity",
                status="completed",
            )
        ],
    )
    service._normalize_loaded_run_status(run)
    assert run.status == "completed"


def test_normalize_loaded_run_status_running_open_queue_becomes_failed(service):
    """Run 'running' z niedomkniętą kolejką po restarcie powinien być failed."""
    run = _make_run_with_jobs(
        status="running",
        jobs=[
            CodingJobState(
                id="job-1",
                model="m1",
                mode="single",
                task="python_sanity",
                status="running",
            )
        ],
    )
    service._normalize_loaded_run_status(run)
    assert run.status == "failed"
    assert run.error_message is not None
    assert "running po restarcie serwisu" in run.error_message


def test_finalize_run_status_rc_zero_with_failed_jobs_sets_partial_success(service):
    """rc=0 i błędy jobów => completed_with_failures z opisem błędów."""
    run = _make_run_with_jobs(
        status="running",
        jobs=[
            CodingJobState(
                id="job-1",
                model="m1",
                mode="single",
                task="python_sanity",
                status="failed",
            )
        ],
    )
    service._finalize_run_status(run, returncode=0, stderr_raw=None)
    assert run.status == "completed_with_failures"
    assert run.error_message is not None
    assert "failed=1" in run.error_message


def test_finalize_run_status_nonzero_finished_queue_without_failures_sets_completed(
    service,
):
    """rc!=0, kolejka domknięta i brak błędów jobów => defensive completed."""
    run = _make_run_with_jobs(
        status="running",
        jobs=[
            CodingJobState(
                id="job-1",
                model="m1",
                mode="single",
                task="python_sanity",
                status="completed",
            )
        ],
    )
    service._finalize_run_status(run, returncode=2, stderr_raw="")
    assert run.status == "completed"
    assert (
        run.error_message == "Scheduler rc=2 mimo kompletnej kolejki bez błędów jobów."
    )
