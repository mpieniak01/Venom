"""Contract coverage for the task preference projection of existing memory."""

from unittest.mock import Mock

import pytest

from venom_core.memory import task_preferences as preferences

_SCOPE = "przy wdrożeniach"
_QUERY = "Jak zaplanować wdrożenie aplikacji?"


def test_task_preference_updates_one_scoped_entry_and_merges_fields():
    store = Mock()
    store.task_preference_metadata.return_value = {}
    entry_id = preferences.save_task_preference(
        _SCOPE, {"length": "short"}, get_store=lambda: store
    )
    store.task_preference_metadata.return_value = (
        store.put_task_preference.call_args.args[2]
    )
    another = preferences.save_task_preference(
        _SCOPE, {"format": "checklist"}, get_store=lambda: store
    )
    assert entry_id == another
    saved_id, description, metadata = store.put_task_preference.call_args.args
    assert saved_id == entry_id
    assert "krótkie odpowiedzi" in description
    assert "lista kontrolna" in description
    assert metadata["preferences"] == {"length": "short", "format": "checklist"}

    other = preferences.save_task_preference(
        _SCOPE, {"language": "pl"}, profile_id="other", get_store=lambda: store
    )
    assert other != entry_id
    assert store.put_task_preference.call_args.args[2]["preferences"] == {
        "language": "pl"
    }


@pytest.mark.parametrize(
    ("text", "values", "profile"),
    [
        ("gotowanie", {"length": "short"}, "user_default"),
        (_SCOPE, {"format": "printable"}, "user_default"),
        (_SCOPE, {}, "user_default"),
        (_SCOPE, {"language": "pl"}, "unknown profile"),
    ],
)
def test_task_preference_rejects_unscoped_or_invalid_writes(text, values, profile):
    store = Mock()
    with pytest.raises(ValueError):
        preferences.save_task_preference(
            text, values, profile_id=profile, get_store=lambda: store
        )
    store.put_task_preference.assert_not_called()


def test_task_preference_ranking_checks_scope_score_and_values():
    store = Mock()
    base = {"type": "task_preference", "topic": "deployment"}
    store.search_task_preferences.return_value = [
        {"metadata": {**base, "preferences": {"length": "regular"}}, "score": 0.1},
        {"metadata": {**base, "preferences": {"length": "detailed"}}, "score": 6.0},
        {"metadata": {**base, "preferences": {"length": "short"}}, "score": 0.7},
    ]
    assert preferences.retrieve_task_preference(_QUERY, get_store=lambda: store) == {
        "length": "short"
    }
    store.search_task_preferences.assert_called_once_with(_QUERY, "user_default")
    assert (
        preferences.retrieve_task_preference(
            "Wdrażanie odpoczynku do rutyny", get_store=lambda: store
        )
        == {}
    )
    assert (
        preferences.retrieve_task_preference(
            "Jak upiec ciasto?", get_store=lambda: store
        )
        == {}
    )
    assert store.search_task_preferences.call_count == 1


def test_task_preference_reports_write_failure_and_tolerates_unavailable_search():
    store = Mock()
    store.task_preference_metadata.return_value = {
        "task_preference_profile": "user_default"
    }
    store.put_task_preference.side_effect = RuntimeError("no embeddings")
    with pytest.raises(RuntimeError, match="could not be saved"):
        preferences.save_task_preference(
            _SCOPE, {"format": "prose"}, get_store=lambda: store
        )
    store.search_task_preferences.side_effect = RuntimeError("no embeddings")
    assert preferences.retrieve_task_preference(_QUERY, get_store=lambda: store) == {}


@pytest.fixture
def embedding_service(monkeypatch):
    from venom_core.memory.embedding_service import EmbeddingService

    transformers = pytest.importorskip("sentence_transformers")
    vector = Mock()
    vector.tolist.return_value = [0.1] * 384
    model = Mock()
    model.get_sentence_embedding_dimension.return_value = 384

    def encode(text, *, convert_to_numpy):
        assert convert_to_numpy
        return [vector] * len(text) if isinstance(text, list) else vector

    model.encode.side_effect = encode
    monkeypatch.setattr(transformers, "SentenceTransformer", lambda _: model)
    return EmbeddingService(service_type="local")


@pytest.fixture
def vector_store(tmp_path, embedding_service):
    from venom_core.memory.vector_store import VectorStore

    pytest.importorskip("lancedb")
    return VectorStore(db_path=str(tmp_path), embedding_service=embedding_service)


def test_task_preference_retrieval_and_graph_deletion(vector_store):
    from venom_core.memory.task_preferences import (
        retrieve_task_preference,
        save_task_preference,
    )
    from venom_core.services.memory_graph_service import build_memory_node

    get_store = Mock(return_value=vector_store)

    note_id = save_task_preference(
        "Przy wdrożeniach wolę krótką checklistę",
        {"format": "checklist"},
        get_store=get_store,
    )
    assert (
        save_task_preference(
            "Przy wdrażaniu wolę krótkie odpowiedzi",
            {"length": "short"},
            get_store=get_store,
        )
        == note_id
    )
    another_id = save_task_preference(
        "Przy wdrożeniach wolę akapity",
        {"format": "prose"},
        profile_id="other_profile",
        get_store=get_store,
    )
    vector_store.upsert("Plan wdrożenia", {"type": "fact"})
    query = "Jak wdrożyć wydanie?"

    assert retrieve_task_preference(query, get_store=get_store) == {
        "format": "checklist",
        "length": "short",
    }
    assert retrieve_task_preference(
        query, profile_id="other_profile", get_store=get_store
    ) == {"format": "prose"}
    assert (
        retrieve_task_preference(query, profile_id="userXdefault", get_store=get_store)
        == {}
    )
    get_store.reset_mock()
    assert (
        retrieve_task_preference(
            "Jak napisać dokumentację projektu?", get_store=get_store
        )
        == {}
    )
    assert (
        retrieve_task_preference("Wdrażanie odpoczynku do rutyny", get_store=get_store)
        == {}
    )
    get_store.assert_not_called()
    assert all(
        result["metadata"].get("type") != "task_preference"
        for result in vector_store.search(query, session_scope=True, session_id="test")
    )

    graph_entries = vector_store.list_entries(entry_id=note_id)
    assert len(graph_entries) == 1
    assert "krótkie odpowiedzi, lista kontrolna" in graph_entries[0]["text"]
    assert (
        build_memory_node(graph_entries[0])["data"]["memory_kind"] == "task_preference"
    )
    assert vector_store.delete_entry(note_id) == 1
    assert vector_store.delete_entry(note_id) == 0
    assert vector_store.list_entries(entry_id=note_id) == []
    assert retrieve_task_preference(query, get_store=get_store) == {}
    assert vector_store.list_entries(entry_id=another_id)


def test_task_preference_requires_matching_semantic_model(vector_store, monkeypatch):
    from venom_core.memory.task_preferences import (
        retrieve_task_preference,
        save_task_preference,
    )

    save_task_preference(
        "W czasie deploymentu odpowiedz w punktach",
        {"format": "bullets"},
        get_store=lambda: vector_store,
    )
    query = "Jak przeprowadzić deployment aplikacji?"
    assert retrieve_task_preference(query, get_store=lambda: vector_store) == {
        "format": "bullets"
    }

    provider = vector_store.embedding_service
    monkeypatch.setattr(
        provider, "get_semantic_embedding", lambda _: ("new-model", [0.1] * 384)
    )
    assert retrieve_task_preference(query, get_store=lambda: vector_store) == {}
    monkeypatch.setattr(provider, "get_semantic_embedding", lambda _: None)
    assert retrieve_task_preference(query, get_store=lambda: vector_store) == {}
    with pytest.raises(RuntimeError, match="Task preference could not be saved"):
        save_task_preference(
            "Przy wdrożeniach używaj akapitów",
            {"format": "prose"},
            get_store=lambda: vector_store,
        )


def test_local_semantic_embedding_skips_deterministic_fallback(
    embedding_service, monkeypatch
):
    class MissingModel:
        def __init__(self, _name):
            raise OSError("weights unavailable")

    monkeypatch.setattr("sentence_transformers.SentenceTransformer", MissingModel)
    assert embedding_service.get_semantic_embedding("wdrażanie") is None
    assert len(embedding_service.get_embedding("wdrażanie")) == 384


def test_task_preference_save_checks_expected_fields_without_overwriting_other_edits():
    store = Mock()
    store.task_preference_metadata.return_value = {
        "task_preference_profile": "user_default",
        "preferences": {"length": "short", "format": "prose"},
    }
    assert preferences.read_task_preference(get_store=lambda: store) == {
        "length": "short",
        "format": "prose",
    }
    with pytest.raises(preferences.TaskPreferenceConflict):
        preferences.save_task_preference(
            _SCOPE,
            {"format": "checklist"},
            get_store=lambda: store,
            expected={"format": None},
        )
    store.put_task_preference.assert_not_called()
    preferences.save_task_preference(
        _SCOPE,
        {"format": "checklist"},
        get_store=lambda: store,
        expected={"format": "prose"},
    )
    assert store.put_task_preference.call_args.args[2]["preferences"] == {
        "length": "short",
        "format": "checklist",
    }
