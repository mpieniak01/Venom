"""Resolve Studio's public source intent against conversation history."""

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from venom_core.contracts.chat import HistoryMessage
from venom_core.services.chat_grounding import (
    PublicSourceRead,
    explicit_wikipedia_lookup,
    grounding_follow_up,
    grounding_kind,
    is_rss_read_request,
    is_wikipedia_follow_up,
    rss_editorial_query,
    wikipedia_follow_up_query,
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
    asks_for_paired_reads,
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
_MAX_RETAINED_WIKI_ARTICLES = 4
_WIKI_CITATION_NUMBER = re.compile(r"\[(\d+)\](?!\s*\()")
_WIKI_MISSING_FOLLOWUP = re.compile(
    r"(?:[^.!?]{0,40}\b)?czy (?:jest|masz|mamy) potwierdzenie"
    r"(?: (?:odczytu|tego tytułu|tego hasła))?[.!?]*(?:\s+nie [^?!.]{1,80}[.!]?)?|"
    r"nie podstawiaj podobnie brzmiącego hasła[.!] potrzebuję wyniku sprawdzenia tej frazy[.!?]?|"
    r"bez podstawiania podobnego tytułu[.!?]?|"
    r"(?:krótko )?powiedz,? (?:czy masz źródło do odpowiedzi|"
    r"tylko,? czy potwierdziłeś takie źródło)[.!?]?",
    re.I,
)


def combine_wikipedia_reads(
    previous: PublicSourceEvidence, current: PublicSourceEvidence
) -> PublicSourceEvidence:
    articles: dict[str, str] = {}
    # Keep the new receipt first, so citations produced for the latest read stay valid.
    for evidence in (current, previous):
        matches = list(_WIKI_ARTICLE.finditer(evidence.excerpt))
        for index, match in enumerate(matches):
            end = (
                matches[index + 1].start()
                if index + 1 < len(matches)
                else len(evidence.excerpt)
            )
            articles.setdefault(
                match[2], evidence.excerpt[match.start() : end].rstrip()
            )
    if not articles:
        return current
    return PublicSourceEvidence(
        "wiki", excerpt=_bounded_wiki_excerpt(articles.values())
    )


def _bounded_wiki_excerpt(articles: Iterable[str]) -> str:
    remaining = MAX_PUBLIC_EXCERPT_CHARS
    retained: list[tuple[str, str]] = []
    for article in articles:
        numbered = f"[{len(retained) + 1}]" + article[article.index("]") + 1 :]
        header_match = _WIKI_ARTICLE.match(numbered)
        if header_match is None:
            continue
        header, body = numbered[: header_match.end()], numbered[header_match.end() :]
        cost = len(header) + 1 + bool(retained)
        if not body or cost > remaining:
            continue
        retained.append((header, body))
        remaining -= cost
        if len(retained) == _MAX_RETAINED_WIKI_ARTICLES:
            break
    if not retained:
        return ""
    share = 1 + remaining // len(retained)
    return "\n".join(header + body[:share] for header, body in retained)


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


def _source_reuse(message: str, evidence: PublicSourceEvidence | None) -> bool:
    return bool(
        asks_for_paired_reads(message)
        or asks_about_previous_scope(message)
        or asks_for_used_wikipedia_link(message)
        or _WIKI_MISSING_FOLLOWUP.fullmatch(message.strip())
        or previous_public_fact_context(message, evidence)
    )


def _latest_wikipedia_reads(
    records: list[dict[str, object]],
) -> list[PublicSourceEvidence]:
    reads = []
    targets = set()
    for end in range(len(records), 1, -2):
        pair = records[end - 2 : end]
        evidence = _previous_evidence(pair)
        if evidence is None or evidence.scope != "wiki":
            break
        user_text = str(pair[0].get("content", ""))
        if _source_reuse(user_text, evidence):
            continue
        if not (
            is_wikipedia_follow_up(user_text)
            or _WIKI_RIVER_FOLLOWUP.fullmatch(user_text.strip())
            or grounding_kind(user_text) == PublicSourceRead.WIKIPEDIA
        ):
            break
        article = _WIKI_ARTICLE.match(evidence.excerpt)
        if article and article[2] not in targets:
            reads.append(evidence)
            targets.add(article[2])
        if len(reads) == 2:
            break
    return reads


def _paired_read_plan(
    message: str, records: list[dict[str, object]]
) -> StudioSourcePlan:
    reads = _latest_wikipedia_reads(records)
    if len(reads) == 2:
        latest, previous = reads
        combined = combine_wikipedia_reads(previous, latest)
        context = previous_public_fact_context(message, combined)
        if context:
            return StudioSourcePlan(None, False, None, context, combined)
    return StudioSourcePlan(
        None, False, "Nie mam potwierdzenia dwóch odczytów źródeł.", "", None
    )


def _wikipedia_lookup_template(
    message: str, previous_users: list[str], prior: PublicSourceEvidence
) -> str | None:
    if not is_wikipedia_follow_up(message):
        return None
    for earlier in reversed(previous_users):
        if query := wikipedia_follow_up_query(message, earlier):
            return query
        if not (is_wikipedia_follow_up(earlier) or _source_reuse(earlier, prior)):
            break
    return None


def _repeat_wikipedia_plan(
    message: str,
    previous_users: list[str],
    prior: PublicSourceEvidence | None,
    *,
    provided_information_only: bool,
    use_notes: bool,
) -> StudioSourcePlan | None:
    if prior is None or prior.scope not in {"wiki", "unavailable"}:
        return None
    query = _wikipedia_lookup_template(message, previous_users, prior)
    if explicit_topic := _WIKI_RIVER_FOLLOWUP.fullmatch(message.strip()):
        query = (
            f"Korzystając z polskiej Wikipedii, podaj, nad jaką rzeką leży "
            f"{explicit_topic['topic']}."
        )
    if (
        query is None
        or provided_information_only
        or lookup_forbidden(message, previous_users)
    ):
        return None
    if grounding_kind(query, use_notes=use_notes) is None:
        return StudioSourcePlan(None, False, previous_scope_reply(None), "", None)
    retained = prior if prior.scope == "wiki" else None
    return StudioSourcePlan(query, False, None, "", retained)


def _prior_studio_source_context(
    message: str,
    previous: str,
    prior: PublicSourceEvidence | None,
    local_qualification: bool,
    explicit_rss: bool,
    *,
    use_notes: bool,
    provided_information_only: bool,
) -> tuple[str | None, str]:
    if explicit_wikipedia_lookup(message):
        # A fresh target may never inherit the previous turn's scope.
        return None, ""
    scope_reply, prior_context = _previous_source_context(
        message, prior, local_qualification, explicit_rss
    )
    if (
        not use_notes
        and not provided_information_only
        and prior is None
        and asks_about_previous_scope(previous)
        and _WIKI_MISSING_FOLLOWUP.fullmatch(message.strip())
    ):
        scope_reply = previous_scope_reply(None)
    return scope_reply, prior_context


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
    if (
        not use_notes
        and not explicit_wikipedia_lookup(message)
        and asks_for_paired_reads(message)
    ):
        return _paired_read_plan(message, history_records)
    if repeat := _repeat_wikipedia_plan(
        message,
        previous_users,
        prior_evidence,
        provided_information_only=provided_information_only,
        use_notes=use_notes,
    ):
        return repeat
    explicit_rss = (
        local_qualification and query is not None and is_rss_read_request(query)
    )
    scope_reply, prior_context = _prior_studio_source_context(
        message,
        previous,
        prior_evidence,
        local_qualification,
        explicit_rss,
        use_notes=use_notes,
        provided_information_only=provided_information_only,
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
    requested = query
    query = _supported_source_query(
        query, explicit_rss=explicit_rss, use_notes=use_notes
    )
    if (
        requested
        and query is None
        and not use_notes
        and explicit_wikipedia_lookup(requested)
    ):
        return StudioSourcePlan(None, False, previous_scope_reply(None), "", None)
    return StudioSourcePlan(
        query,
        explicit_rss,
        scope_reply,
        prior_context,
        _retained_source_evidence(
            message,
            prior_evidence,
            scope_reply,
            keep=bool(prior_context),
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
            and (
                _WIKI_MISSING_FOLLOWUP.fullmatch(message.strip()) is not None
                or re.search(r"\b(?:ten tytuł|to hasło)\b", message, re.I)
            )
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
        and prior_evidence.scope in {"wiki", "wiki_title_missing", "unavailable"}
        and _WIKI_MISSING_FOLLOWUP.fullmatch(message.strip())
    ):
        scope_reply = previous_scope_reply(prior_evidence)
    if asks_about_previous_scope(message) and not explicit_rss:
        scope_reply = previous_scope_reply(prior_evidence)
    if (
        scope_reply is None
        and not explicit_rss
        and re.search(r"\b(?:według|na podstawie) (?:tego )?źródła\b", message, re.I)
        and (
            prior_evidence is None
            or prior_evidence.scope in {"wiki_title_missing", "unavailable"}
        )
    ):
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
