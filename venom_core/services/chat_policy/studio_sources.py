"""Resolve Studio's public source intent against conversation history."""

import re
from collections import Counter
from dataclasses import dataclass

from venom_core.contracts.chat import HistoryMessage
from venom_core.services.chat_grounding import (
    grounding_follow_up,
    grounding_kind,
    is_rss_read_request,
    rss_editorial_query,
)
from venom_core.services.chat_policy.direct_calculator import (
    plan_studio_calculator_command,
)
from venom_core.services.chat_policy.qualified_chat_revisions import (
    lookup_forbidden,
    lookup_text_outside_quoted_task,
    public_lookup_query,
    source_revision_hint,
)
from venom_core.services.public_source_evidence import (
    MAX_PUBLIC_EXCERPT_CHARS,
    PublicSourceEvidence,
    asks_about_previous_scope,
    previous_public_fact_context,
    previous_scope_reply,
    previous_verified_fact_reply,
)

_WIKI_RIVER_FOLLOWUP = re.compile(
    r"teraz sprawdź,? nad jaką rzeką leży (?P<topic>[^,.!?;\n]{1,100})"
    r"(?:[.!] chodzi o miasto, nie powiat)?[.!?]?",
    re.I,
)
_WIKI_LINK_ONLY = re.compile(
    r"(?:na końcu )?(?:zostaw|pozostaw|podaj|pokaż) "
    r"(?:tylko|wyłącznie|sam(?:o|e)?) "
    r"(?:użyte źródło|(?:link|odnośnik|adres) do użytego hasła)[.!?]?",
    re.I,
)
_WIKI_ARTICLE = re.compile(
    r'^\[(\d+)\] [^|\n]+ \| (https://pl\.wikipedia\.org/wiki/[^\s|<>"]+) \| ',
    re.M,
)
_WIKI_CITATION = re.compile(r'https://pl\.wikipedia\.org/wiki/[^\s|<>"\]]+')
_WIKI_CITATION_NUMBER = re.compile(r"\[(\d+)\](?!\s*\()")
_WIKI_MISSING_FOLLOWUP = re.compile(
    r"nie podstawiaj podobnie brzmiącego hasła[.!] potrzebuję wyniku sprawdzenia tej frazy[.!?]?|"
    r"bez podstawiania podobnego tytułu[.!?]?|"
    r"(?:krótko )?powiedz,? (?:czy masz źródło do odpowiedzi|"
    r"tylko,? czy potwierdziłeś takie źródło)[.!?]?",
    re.I,
)


def combine_wikipedia_reads(
    previous: PublicSourceEvidence, current: PublicSourceEvidence
) -> PublicSourceEvidence:
    half = MAX_PUBLIC_EXCERPT_CHARS // 2
    return PublicSourceEvidence(
        "wiki", excerpt=f"{previous.excerpt[: half - 1]}\n{current.excerpt[:half]}"
    )


@dataclass(frozen=True)
class StudioSourcePlan:
    query: str | None
    explicit_rss: bool
    scope_reply: str | None
    prior_context: str
    retained_evidence: PublicSourceEvidence | None


def _previous_evidence(history: list[dict[str, object]]) -> PublicSourceEvidence | None:
    if len(history) < 2:
        return None
    user, assistant = history[-2:]
    if (
        user.get("role") != "user"
        or assistant.get("role") != "assistant"
        or not assistant.get("request_id")
        or user.get("request_id") != assistant.get("request_id")
        or assistant.get("status") != "COMPLETED"
        or assistant.get("finish_reason") == "length"
    ):
        return None
    return PublicSourceEvidence.from_record(assistant.get("public_source_evidence"))


def asks_for_used_wikipedia_link(message: str) -> bool:
    """Identify a request for only the proven address of the previous source."""
    return _WIKI_LINK_ONLY.fullmatch(message.strip()) is not None


def _previous_wikipedia_link(
    evidence: PublicSourceEvidence | None, history: list[dict[str, object]]
) -> str:
    if evidence is None or evidence.scope != "wiki":
        return previous_scope_reply(evidence)
    sources = _WIKI_ARTICLE.findall(evidence.excerpt)
    articles = {address for _, address in sources}
    if len(articles) == 1:
        return next(iter(articles))
    counts = Counter(number for number, _ in sources)
    numbered = {number: address for number, address in sources if counts[number] == 1}
    # A short continuation can omit the address while retaining the whole read.
    # Resolve only citations emitted with the same completed source evidence.
    for index in range(len(history), 1, -2):
        turn = history[index - 2 : index]
        if _previous_evidence(turn) != evidence:
            break
        text = str(turn[-1].get("content", ""))
        addresses = _WIKI_CITATION.findall(text)
        cited = {
            address if address in articles else address.rstrip(".,;:!?)}")
            for address in addresses
        } & articles
        cited.update(
            numbered[number]
            for number in _WIKI_CITATION_NUMBER.findall(text)
            if number in numbered
        )
        if cited:
            if len(cited) == 1:
                return next(iter(cited))
            break
    return "Nie mogę wskazać jednego użytego odnośnika."


def plan_studio_source(
    message: str,
    history: list[HistoryMessage],
    history_records: list[dict[str, object]],
    *,
    local_qualification: bool,
    provided_information_only: bool,
    use_notes: bool = False,
) -> StudioSourcePlan:
    """Resolve source reuse and external lookup intent without executing a read."""
    if not use_notes and plan_studio_calculator_command(message) is not None:
        return StudioSourcePlan(None, False, None, "", None)
    previous_users = [turn.content for turn in history if turn.role == "user"]
    previous = previous_users[-1] if previous_users else ""
    query: str | None = grounding_follow_up(
        lookup_text_outside_quoted_task(message), previous
    )
    prior_evidence = _previous_evidence(history_records) if not use_notes else None
    if (
        not use_notes
        and not provided_information_only
        and (
            prior_evidence is None
            or prior_evidence.scope in {"wiki", "wiki_title_missing", "unavailable"}
        )
        and asks_for_used_wikipedia_link(message)
    ):
        reply = _previous_wikipedia_link(prior_evidence, history_records)
        return StudioSourcePlan(None, False, reply, "", prior_evidence)
    wiki_followup = (
        _WIKI_RIVER_FOLLOWUP.fullmatch(message.strip())
        if prior_evidence is not None and prior_evidence.scope == "wiki"
        else None
    )
    if wiki_followup and not provided_information_only:
        query = f"Korzystając z polskiej Wikipedii, podaj, nad jaką rzeką leży {wiki_followup['topic']}."
    explicit_rss = (
        local_qualification and query is not None and is_rss_read_request(query)
    )
    scope_reply, prior_context = _previous_source_context(
        message, prior_evidence, local_qualification, explicit_rss
    )
    query = _lookup_query(
        message,
        previous_users,
        query,
        local_qualification,
        provided_information_only,
        scope_reply,
        prior_context,
    )
    query = _supported_source_query(
        query, explicit_rss=explicit_rss, use_notes=use_notes
    )
    return StudioSourcePlan(
        query,
        explicit_rss,
        scope_reply,
        prior_context,
        _retained_source_evidence(
            message,
            prior_evidence,
            scope_reply,
            keep=bool(prior_context or wiki_followup),
        ),
    )


def _supported_source_query(
    query: str | None, *, explicit_rss: bool, use_notes: bool
) -> str | None:
    if explicit_rss and query is not None:
        query = rss_editorial_query(query)
    if query is not None and grounding_kind(query, use_notes=use_notes) is None:
        return None
    return query


def _retained_source_evidence(
    message: str,
    evidence: PublicSourceEvidence | None,
    scope_reply: str | None,
    *,
    keep: bool,
) -> PublicSourceEvidence | None:
    if evidence is None or keep:
        return evidence
    if scope_reply and (
        evidence.scope in {"wiki", "wiki_title_missing"}
        or (
            evidence.scope == "unavailable"
            and _WIKI_MISSING_FOLLOWUP.fullmatch(message.strip()) is not None
        )
    ):
        return evidence
    return None


def _previous_source_context(
    message: str,
    prior_evidence: PublicSourceEvidence | None,
    local_qualification: bool,
    explicit_rss: bool,
) -> tuple[str | None, str]:
    scope_reply = None
    if (
        prior_evidence is not None
        and prior_evidence.scope in {"wiki_title_missing", "unavailable"}
        and _WIKI_MISSING_FOLLOWUP.fullmatch(message.strip())
    ):
        scope_reply = previous_scope_reply(prior_evidence)
    if asks_about_previous_scope(message) and not explicit_rss:
        scope_reply = previous_scope_reply(prior_evidence)
    if local_qualification and not explicit_rss and scope_reply is None:
        scope_reply = previous_verified_fact_reply(message, prior_evidence)
    prior_context = (
        "" if explicit_rss else previous_public_fact_context(message, prior_evidence)
    )
    return scope_reply, prior_context


def _lookup_query(
    message: str,
    previous_users: list[str],
    query: str | None,
    local_qualification: bool,
    provided_information_only: bool,
    scope_reply: str | None,
    prior_context: str,
) -> str | None:
    if (
        scope_reply
        or prior_context
        or provided_information_only
        or lookup_forbidden(message, previous_users)
    ):
        return None
    if local_qualification and source_revision_hint(message):
        return None
    if query is None:
        return None
    return public_lookup_query(query) if local_qualification else query
