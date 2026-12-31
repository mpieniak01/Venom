"""Tests for API dependency helpers."""

import pytest

from venom_core.api import dependencies as deps


@pytest.fixture(autouse=True)
def isolate_api_dependencies():
    # Clearing a getter cache alone leaves the test double in its module global.
    originals = (
        (deps.set_orchestrator, deps._orchestrator),
        (deps.set_state_manager, deps._state_manager),
        (deps.set_vector_store, deps._vector_store),
        (deps.set_graph_store, deps._graph_store),
        (deps.set_lessons_store, deps._lessons_store),
        (deps.set_session_store, deps._session_store),
    )
    try:
        for setter, _ in originals:
            setter(None)
        yield
    finally:
        for setter, original in originals:
            setter(original)


def test_getters_raise_when_missing(monkeypatch):
    # Wyłączamy tryb testowy dla tej jednej funkcji, żeby sprawdzić rzucanie błędów
    monkeypatch.setattr(deps, "is_testing_mode", lambda: False)
    with pytest.raises(RuntimeError):
        deps.get_orchestrator()
    with pytest.raises(RuntimeError):
        deps.get_state_manager()
    with pytest.raises(RuntimeError):
        deps.get_vector_store()
    with pytest.raises(RuntimeError):
        deps.get_graph_store()
    with pytest.raises(RuntimeError):
        deps.get_lessons_store()
    with pytest.raises(RuntimeError):
        deps.get_session_store()


def test_setters_and_getters_return_instances():
    orchestrator = object()
    state_manager = object()
    vector_store = object()
    graph_store = object()
    lessons_store = object()

    deps.set_orchestrator(orchestrator)
    deps.set_state_manager(state_manager)
    deps.set_vector_store(vector_store)
    deps.set_graph_store(graph_store)
    deps.set_lessons_store(lessons_store)

    assert deps.get_orchestrator() is orchestrator
    assert deps.get_state_manager() is state_manager
    assert deps.get_vector_store() is vector_store
    assert deps.get_graph_store() is graph_store
    assert deps.get_lessons_store() is lessons_store
