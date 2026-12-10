"""Bind complete, reorderable clauses to explicit Studio evidence slots."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from venom_core.services.chat_policy.studio_delivery_evidence import (
    delivery_evidence_status,
)

_HOUR_WORD = "godzinę"

_NAME = r"[^\W\d_]+(?:-[^\W\d_]+)?"
_TIME = r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9]"
_DAY = r"(?:w poniedziałek|we wtorek|w środę|w czwartek|w piątek|w sobotę|w niedzielę)"
_COUNTS = {
    "jeden": 1,
    "jedną": 1,
    "jednego": 1,
    "dwa": 2,
    "dwie": 2,
    "dwóch": 2,
    "trzy": 3,
    "trzech": 3,
    "cztery": 4,
    "czterech": 4,
    "pięć": 5,
    "pięciu": 5,
    "sześć": 6,
    "sześciu": 6,
    "siedem": 7,
    "siedmiu": 7,
    "osiem": 8,
    "ośmiu": 8,
    "dziewięć": 9,
    "dziewięciu": 9,
    "dziesięć": 10,
    "dziesięciu": 10,
}
_NUMBER = rf"(?:{'|'.join(_COUNTS)}|[0-9]{{1,4}})"
_TOPIC = r"[^.!?,;„”\"]{2,75}"
_ROLES = r"(?:kierowniczka|kierownik|koordynatorka|koordynator|redaktorka|redaktor)"
_END = re.compile(
    r"[.!?](?:\s+|$)|;\s*|,\s+(?:(?:a|ale|lecz|natomiast|zaś)\s+|"
    r"(?=(?:(?:pierwsz[ąya]|drug[ąiya]|odpowiedzi|protokołu weryfikacji|w grafiku)\b|"
    rf"{_NUMBER} (?:nikt nie sprawdził|jeszcze nie przejrzano)\b)))",
    re.I,
)
_QUESTION = re.compile(
    r"(?:co|czego|czy|kto|czyj|jak(?:i|ie|a)?|któr[aeąy]|podaj|zapisz|oddziel|rozdziel|zachowaj|wypisz|"
    r"zaktualizuj|podsumuj|rozpisz|wskaż|wymień|wyodrębnij|stan proszę)\b[^.!?]{2,120}",
    re.I,
)


_ACCOUNT_QUESTION = re.compile(
    r"(?:wypisz|wskaż|rozdziel|oddziel)[,:]? co (?:stanowi|jest) relacj[ęą]",
    re.I,
)
_ACCOUNT_QUESTION_TAIL = re.compile(
    r"co (?:wpis|wpisem|stanowi wpis|jest wpisem)", re.I
)


@dataclass(frozen=True)
class _Turn:
    clauses: tuple[str, ...]
    request: str

    @classmethod
    def parse(cls, text: str) -> _Turn:
        if not text or len(text) > 650:
            return cls((), "")
        parts = tuple(part for part in _END.split(text) if part)
        if (
            len(parts) >= 3
            and _ACCOUNT_QUESTION.fullmatch(parts[-2])
            and _ACCOUNT_QUESTION_TAIL.fullmatch(parts[-1])
        ):
            parts = (*parts[:-2], f"{parts[-2]}, a {parts[-1]}")
        if len(parts) < 2 or not _QUESTION.fullmatch(parts[-1]):
            return cls((), "")
        return cls(parts[:-1], parts[-1])

    def bind(self, **roles: str) -> dict[str, re.Match[str]] | None:
        """Fill every slot exactly once. A clause outside the slots invalidates the binding."""
        if len(self.clauses) != len(roles):
            return None
        result = {}
        available = set(range(len(self.clauses)))
        for slot, pattern in roles.items():
            matches = [
                (i, m)
                for i in available
                if (m := re.fullmatch(pattern, self.clauses[i], re.I))
            ]
            if len(matches) != 1:
                return None
            i, result[slot] = matches[0]
            available.remove(i)
        return result


def _number(word: str) -> int:
    return int(word) if word.isdecimal() else _COUNTS[word.casefold()]


def _same_groups(a: re.Match[str], b: re.Match[str], *keys: str) -> bool:
    return all(a[k].casefold() == b[k].casefold() for k in keys)


def _sentence(text: str) -> str:
    return text[0].upper() + text[1:] + "."


_TASK_ACTIONS = {
    "przejrzeć": r"przejrz(?:ał[ao]?|ano)",
    "sprawdzić": r"sprawdz(?:ił[ao]?|ono)",
    "zweryfikować": r"zweryfikow(?:ał[ao]?|ano)",
}
_TASK = (
    rf"w (?:harmonogramie jest|wykazie zapisano) polecenie [„\"]"
    rf"(?P<task>(?P<action>{'|'.join(_TASK_ACTIONS)}) {_TOPIC})[”\"]"
)
_EMPTY_DATE = (
    r"(?:rubryka daty wykonania jest pusta|pole daty wykonania pozostaje puste|"
    r"w (?:rubryce|polu) daty wykonania (?:brak wpisu|nie ma wpisu))"
)
_TASK_CONFIRMED = r"podpisany (?:protokół|wpis) potwierdza wykonanie (?:tego )?zadania"
_OBSERVED_TASK = rf"(?P<event>(?:{'|'.join(_TASK_ACTIONS.values())}) {_TOPIC})"
_OBSERVATION = (
    rf"(?P<actor>{_NAME}) podał[ao]?, że {_OBSERVED_TASK} o (?P<time>{_TIME})"
)
_OBSERVATION_BY = rf"według (?P<actor>{_NAME}) {_OBSERVED_TASK} o (?P<time>{_TIME})"
_UNCHECKED = rf"(?:nie widział[ao]?(?: natomiast)?, czy {_TOPIC}|czy {_TOPIC}, (?P<observer>{_NAME}) nie sprawdził[ao]?)"


def _task_report(text: _Turn, previous: _Turn) -> str | None:
    if initial := text.bind(task=_TASK, date=_EMPTY_DATE):
        return (
            f"Zapisano zadanie „{initial['task']['task']}”. "
            "Brak potwierdzenia wykonania i daty."
        )
    if confirmed := text.bind(task=_TASK, date=_EMPTY_DATE, proof=_TASK_CONFIRMED):
        return f"{_sentence(confirmed['proof'][0])} Brak daty wykonania."
    signed = previous.bind(task=_TASK, date=_EMPTY_DATE, proof=_TASK_CONFIRMED)
    anchor = signed or previous.bind(task=_TASK, date=_EMPTY_DATE)
    report = text.bind(report=_OBSERVATION, gap=_UNCHECKED)
    by_source = text.bind(report=_OBSERVATION_BY, gap=_UNCHECKED)
    if anchor is None or not (report or by_source):
        return None
    parts = report or by_source
    assert parts is not None
    event = parts["report"]
    task = anchor["task"]
    source_target = task["task"].split(maxsplit=1)[1].casefold()
    reported_action, reported_target = event["event"].casefold().split(maxsplit=1)
    if re.fullmatch(_TASK_ACTIONS[task["action"].casefold()], reported_action) is None:
        return None
    if reported_target != source_target and not source_target.startswith(
        reported_target + " "
    ):
        return None
    gap = parts["gap"][0]
    observer = parts["gap"]["observer"]
    if observer and event["actor"].casefold() not in _case_forms(observer):
        return None
    observation = f"{_sentence(event[0])} {_sentence(gap)}"
    if signed:
        return f"{_sentence(signed['proof'][0])} Brak daty wykonania w rubryce. {observation}"
    return observation


_PAIR_NO_DISPATCH = r"żadn(?:ego z nich|ej oferty) nie wysłano"
_PAIR_ACCEPTED = rf"pierwsz(?:y|ą)(?: (?P<topic>kosztorys|ofertę))? (?P<decision>zaakceptował[ao]?|zatwierdził[ao]?) (?P<actor>{_ROLES})"
_PAIR_PENDING = r"drug(?:i nadal do niego czeka|ą ofertę dopiero złożono)"
_PAIR_NEXT_ACCEPTANCE = r"drug(?:i został tymczasem zaakceptowany|ą też zaakceptowano)"
_PAIR_REPORT = (
    rf"(?P<actor>{_NAME}) podał[ao]?, że przesłano jedynie (?P<sent>pierwszy|drugi)"
)
_PAIR_REPORT_BY = (
    rf"zgodnie z raportem (?P<actor>{_NAME}) wysłano wyłącznie (?P<sent>pierwszą|drugą)"
)
_OFFER_NOUN = "ofertę"


def _dispatch_update(
    text: _Turn, *, offer: bool, approval_line: str, pending: str
) -> str | None:
    updated = text.bind(
        approved=_PAIR_NEXT_ACCEPTANCE,
        report=_PAIR_REPORT_BY if offer else _PAIR_REPORT,
    )
    if not updated:
        return None
    report = updated["report"]
    if offer != updated["approved"][0].casefold().startswith("drugą"):
        return None
    sent_first = report["sent"].casefold().startswith("pierwsz")
    noun = _OFFER_NOUN if offer else "kosztorys"
    document_forms = (
        ("pierwszej oferty", "drugiej oferty")
        if offer
        else ("pierwszego kosztorysu", "drugiego kosztorysu")
    )
    unsent = document_forms[1 if sent_first else 0]
    return (
        f"{approval_line} "
        f"{pending} też zaakceptowano. {_sentence(report[0] + ' ' + noun)} "
        f"Nie wysłano {unsent}."
    )


def _dispatch(text: _Turn, previous: _Turn) -> str | None:
    slots = {
        "approval": _PAIR_ACCEPTED,
        "pending": _PAIR_PENDING,
        "sent": _PAIR_NO_DISPATCH,
    }
    initial = text.bind(**slots)
    first = initial or previous.bind(**slots)
    if first is None:
        return None
    approval = first["approval"]
    topic = approval["topic"]
    offer = _OFFER_NOUN in first["pending"][0].casefold()
    if (
        (topic is None and not offer)
        or (topic is not None and offer != (topic.casefold() == _OFFER_NOUN))
        or offer != ("oferty" in first["sent"][0].casefold())
    ):
        return None
    approved = "Pierwszą ofertę" if offer else "Pierwszy kosztorys"
    pending = "Drugą ofertę" if offer else "Drugi kosztorys"
    if initial:
        waiting = "złożono i nadal czeka" if offer else "nadal czeka"
        return (
            f"{approved} {approval['decision']} {approval['actor']}. "
            f"{pending} {waiting} na zatwierdzenie. Żadnego dokumentu nie wysłano."
        )
    approval_line = f"{approved} {approval['decision']} {approval['actor']}."
    return _dispatch_update(
        text, offer=offer, approval_line=approval_line, pending=pending
    )


_MEASURE_DECLARATION = (
    r"(?:w protokole wpisano|na karcie zapisano) (?P<measure>masę|wysokość) "
    r"(?P<value>[0-9]{1,5}) (?P<unit>g|cm)"
)
_MEASURE_REQUIRED = (
    r"(?:wymagany jest|do zamknięcia odbioru potrzeba) (?:ponowny pomiar|ponownego pomiaru) "
    r"i (?:podpis|podpisu) (?P<authority>inspektora|inspektorki|kontrolera|kontrolerki)"
)
_MEASURE_MISSING = r"(?:tych kroków|pomiaru ponownego i podpisu (?:inspektora|inspektorki|kontrolera|kontrolerki)) jeszcze nie było"
_MEASURE_OBSERVED = (
    r"(?:ponowny pomiar potwierdził|w powtórnym pomiarze wyszło) "
    r"(?P<value>[0-9]{1,5}) (?P<unit>g|cm)"
)
_SIGNERS = {
    "inspektor": "inspektora",
    "inspektorka": "inspektorki",
    "kontroler": "kontrolera",
    "kontrolerka": "kontrolerki",
}
_MEASURE_SIGN = (
    rf"(?P<actor>{'|'.join(_SIGNERS)}) przyjdzie podpisać (?P<when>jutro|{_DAY})"
    rf"|podpis (?P<role>{'|'.join(_SIGNERS.values())}) dopiero (?P<date>jutro|{_DAY})"
)


def _acceptance(text: _Turn, previous: _Turn) -> str | None:
    required = {
        "declared": _MEASURE_DECLARATION,
        "steps": _MEASURE_REQUIRED,
        "pending": _MEASURE_MISSING,
    }
    initial = text.bind(**required)
    source = initial or previous.bind(**required)
    if source is None:
        return None
    recorded = source["declared"]
    signer = source["steps"]["authority"].casefold()
    pending_text = source["pending"][0].casefold()
    if pending_text.startswith("pomiaru") and f"podpisu {signer} " not in pending_text:
        return None
    if initial:
        return (
            f"{_sentence(recorded[0])} To wpis z dokumentu. "
            f"Odbiór pozostaje otwarty, bo brakuje ponownego pomiaru i podpisu {signer}."
        )
    update = text.bind(measure=_MEASURE_OBSERVED, signature=_MEASURE_SIGN)
    if not update or not _same_groups(recorded, update["measure"], "unit"):
        return None
    signed = update["signature"]
    actor = signed["role"] or _SIGNERS[signed["actor"].casefold()]
    if actor.casefold() != signer:
        return None
    when = signed["when"] or signed["date"]
    measurement = update["measure"]
    note = f"Pomiar potwierdził {measurement['value']} {measurement['unit']}."
    if measurement["value"] != recorded["value"]:
        note += f" Wcześniejsza wartość {recorded['value']} {recorded['unit']} pochodziła z dokumentu."
    return f"{note} Podpis {signer} zaplanowano {when}. Odbiór pozostaje otwarty."


_PREFERENCE = r"(?P<actor>fotograf|technik|techniczka) (?:lubi|woli) (?P<choice>pierwsz|drug)ą(?: etykietę| okładkę)?"
_PREFERENCE_AUTHORITY = r"decyzja należy do (?P<role>redaktorki|kierowniczki|koordynatorki) i jeszcze jej nie podjęła"
_PREFERENCE_WAIT = rf"(?P<role>{_ROLES}) jeszcze nie zatwierdził[ao]? żadnej"
_PREFERENCE_DECISION = (
    rf"o zatwierdzeniu dwóch (?:etykiet|okładek) decyduje (?P<role>{_ROLES})"
)
_APPROVAL = rf"(?P<role>{_ROLES}) (?:zatwierdził[ao]?|zaakceptował[ao]?) (?P<choice>pierwsz|drug)ą(?: etykietę| okładkę)?"
_DELAYED_PRINT = r"druk odło(?:żono|żyliśmy) bez (?:nowego )?terminu"
_GOVERNING_ROLE = {
    "redaktorki": "redaktorka",
    "kierowniczki": "kierowniczka",
    "koordynatorki": "koordynatorka",
}


def _version_decision(text: _Turn, previous: _Turn) -> str | None:
    def bind(turn: _Turn) -> tuple[str, re.Match[str]] | None:
        if parts := turn.bind(
            preference=_PREFERENCE, authority=_PREFERENCE_AUTHORITY
        ) or turn.bind(
            preference=_PREFERENCE,
            authority=_PREFERENCE_AUTHORITY,
            document=r"do decyzji są dwie okładki",
        ):
            return _GOVERNING_ROLE[parts["authority"]["role"].casefold()], parts[
                "preference"
            ]
        if (
            parts := turn.bind(
                preference=_PREFERENCE,
                authority=_PREFERENCE_DECISION,
                pending=_PREFERENCE_WAIT,
            )
        ) and _same_groups(parts["authority"], parts["pending"], "role"):
            return parts["authority"]["role"].casefold(), parts["preference"]
        return None

    if initial := bind(text):
        authority, preference = initial
        return (
            f"{preference['actor'].capitalize()} woli {preference['choice']}ą wersję. "
            f"Brak decyzji osoby uprawnionej do zatwierdzenia ({authority})."
        )
    prior = bind(previous)
    update = text.bind(approval=_APPROVAL, printing=_DELAYED_PRINT)
    if (
        prior is None
        or update is None
        or update["approval"]["role"].casefold() != prior[0]
    ):
        return None
    approval = update["approval"]
    return f"{_sentence(approval[0])} Druk odłożono bez terminu."


_CATALOG_GATE = r"(?P<object>nowy cennik|informator) można opublikować dopiero po (?P<check>weryfikacji podatku|sprawdzeniu daty)"
_CATALOG_SUBMITTED = (
    r"(?:złożono go w systemie|plik (?P<file>informatora|cennika) przyjęto w systemie)"
)
_CATALOG_MISSING = (
    r"(?:protokołu weryfikacji jeszcze brak|nadal brak zapisu kontroli daty)"
)
_REPORT_VERIFICATION = (
    rf"(?P<actor>{_NAME} z {_TOPIC}?) potwierdził[ao]? weryfikację o (?P<time>{_TIME})"
    rf"|o (?P<first_time>{_TIME}) sprawdzenie daty potwierdził[ao]? (?P<from_actor>{_NAME} z {_TOPIC})"
)
_CATALOG_OLD = r"(?:na portalu nadal wersja stara|w portalu wciąż widać poprzedni (?P<object>informator|cennik))"


def _bind_catalog_publication(turn: _Turn) -> tuple[str, str] | None:
    slots = {
        "gate": _CATALOG_GATE,
        "submitted": _CATALOG_SUBMITTED,
        "missing": _CATALOG_MISSING,
    }
    if parts := turn.bind(**slots):
        obj = parts["gate"]["object"].casefold()
        tax = parts["gate"]["check"].casefold() == "weryfikacji podatku"
        if tax == ("protokołu" in parts["missing"][0].casefold()) and (
            parts["submitted"]["file"] is None
            or parts["submitted"]["file"].casefold()
            in {"cennika" if tax else "informatora"}
        ):
            return obj, "weryfikacji podatku" if tax else "sprawdzenia daty"
    # Permit an elliptical gate only when the submitted document is named.
    if turn.bind(
        gate=r"publikacja dopiero po (?P<check>sprawdzeniu daty)",
        submitted=r"plik (?P<file>informatora) przyjęto w systemie",
        missing=r"nadal brak zapisu kontroli daty",
    ):
        return "informator", "sprawdzenia daty"
    return None


def _catalog_publication(text: _Turn, previous: _Turn) -> str | None:
    if initial := _bind_catalog_publication(text):
        obj, check = initial
        return (
            f"{obj.capitalize()} złożono w systemie. Brak potwierdzenia {check}. "
            f"Publikacja jest możliwa po zakończeniu {check} i jeszcze jej nie potwierdzono."
        )
    prior = _bind_catalog_publication(previous)
    update = text.bind(report=_REPORT_VERIFICATION, publication=_CATALOG_OLD)
    if prior is None or update is None:
        return None
    obj, check = prior
    report = update["report"]
    publication = update["publication"]["object"]
    if bool(report["first_time"]) != ("daty" in check) or (
        publication is not None and publication.casefold() != obj
    ):
        return None
    return (
        f"{_sentence(report[0])} W portalu nadal widnieje poprzednia wersja. "
        f"Nie potwierdzono opublikowania nowej."
    )


_DATE = r"(?:[1-9]|[12][0-9]|3[01]) (?:stycznia|lutego|marca|kwietnia|maja|czerwca|lipca|sierpnia|września|października|listopada|grudnia)"
_APPROVED_NAME_FIELD = "nazwę"
_APPROVED_FIELDS = (
    r"(?:zaakceptowany komunikat ma|zatwierdzono trzy pola komunikatu:) "
    rf"{_APPROVED_NAME_FIELD} (?P<name>{_TOPIC}?), datę (?P<date>{_DATE})(?: i| oraz) godzinę (?P<time>{_TIME})"
)
_FIELD_NAMES = {
    _APPROVED_NAME_FIELD: _APPROVED_NAME_FIELD,
    "nazwa": _APPROVED_NAME_FIELD,
    "nazwie": _APPROVED_NAME_FIELD,
    "datę": "datę",
    "data": "datę",
    "dacie": "datę",
    _HOUR_WORD: _HOUR_WORD,
    "godzina": _HOUR_WORD,
    "godzinie": _HOUR_WORD,
}
_FIELDS_LIST = rf"(?:{'|'.join(_FIELD_NAMES)})(?:(?: i | oraz |, )(?:{'|'.join(_FIELD_NAMES)})){{0,2}}"
_DRAFT_FIELDS = rf"(?:roboczy SMS zawiera|wersja robocza wiadomości obejmuje) tylko (?P<fields>{_FIELDS_LIST})"
_SENT_FIELDS = rf"(?:w wysłanym SMS-ie widzę|nadana wiadomość zawiera tylko) (?P<fields>{_FIELDS_LIST})"
_FOCUS_FIELD = rf"pytam o (?:{_APPROVED_NAME_FIELD}|datę|godzinę)"


def _field_set(value: str) -> set[str]:
    return {
        _FIELD_NAMES[f.casefold()]
        for f in re.split(r" i | oraz |, ", value, flags=re.I)
    }


def _field_status(text: _Turn, previous: _Turn) -> str | None:
    slots = {"approved": _APPROVED_FIELDS, "draft": _DRAFT_FIELDS}
    if parts := text.bind(**slots):
        approved = parts["approved"]
        return (
            f"Zatwierdzono nazwę {approved['name']}, datę {approved['date']} i godzinę {approved['time']}. "
            f"{_sentence(parts['draft'][0])}"
        )
    prior = previous.bind(**slots)
    update = text.bind(sent=_SENT_FIELDS) or text.bind(
        sent=_SENT_FIELDS, focus=_FOCUS_FIELD
    )
    ask = re.fullmatch(
        r"co (?:można powiedzieć|zapisać) o (?P<key>nazwie|dacie|godzinie)",
        text.request,
        re.I,
    )
    if prior is None or update is None or ask is None:
        return None
    field = _FIELD_NAMES[ask["key"].casefold()]
    focus = update.get("focus")
    if focus is not None and focus[0].split()[-1].casefold() != field:
        return None
    key = {_APPROVED_NAME_FIELD: "name", "datę": "date", _HOUR_WORD: "time"}[field]
    value = prior["approved"][key]
    if field not in _field_set(update["sent"]["fields"]):
        return f"Zatwierdzono {field} {value}, ale nie ma jej w nadanej wiadomości."
    return f"Zatwierdzono {field} {value} i to pole znajduje się w nadanej wiadomości."


_BATCH_TOTAL = r"(?:dostarczono|przyjęto) (?P<count>[0-9]{1,4}) (?P<items>kompletów|paczek|pudełek)"
_BATCH_OPEN = rf"(?:otworzono (?P<open_count>{_NUMBER})(?: (?P<open_items>paczek|kompletów|pudełek))?|(?P<first_count>{_NUMBER}) otwarto)"
_BATCH_PENDING = rf"(?P<count>{_NUMBER}) (?:nikt nie sprawdził|jeszcze nie przejrzano)"
_BATCH_DELAY = r"(?:przełożono dalsze sprawdzanie|dalszy przegląd odłożony)"


def _batch_status(text: _Turn, previous: _Turn) -> str | None:
    slots = {"total": _BATCH_TOTAL, "opened": _BATCH_OPEN, "pending": _BATCH_PENDING}
    initial = text.bind(**slots)
    source = initial or previous.bind(**slots)
    if source is None or not (initial or text.bind(delay=_BATCH_DELAY)):
        return None
    total = source["total"]
    opened = source["opened"]
    explicit_items = opened["open_items"]
    opened_count = _number(opened["open_count"] or opened["first_count"])
    pending_count = _number(source["pending"]["count"])
    if opened_count + pending_count != int(total["count"]) or (
        explicit_items is not None
        and total["items"].casefold() != explicit_items.casefold()
    ):
        return None
    scope = f"Otworzono {opened_count} z {total['count']} {total['items']}, a {pending_count} nadal nie sprawdzono."
    if initial:
        return f"{_sentence(total[0])} {scope}"
    return (
        f"Dalsze sprawdzanie odłożono. Wcześniejsze otwarcie pozostaje faktem. {scope}"
    )


_HOURS_OLD = (
    rf"(?:w notatce sklep otwiera się o |dotychczasowe otwarcie to )(?P<hour>{_TIME})"
)
_HOURS_NEW = (
    rf"od (?P<hour>{_TIME}) tylko po (?P<event>wymianie) (?P<object>{_TOPIC})"
    rf"|po potwierdzeniu (?P<change>ustawienia) (?P<thing>{_TOPIC}) przejdziemy na otwarcie o (?P<new_hour>{_TIME})"
)
_HOURS_UNCONFIRMED = r"wymiana nadal bez potwierdzenia|potwierdzenia ustawienia (?P<object>bramy) jeszcze nie ma"
_HOURS_REPORTED = rf"(?P<actor>osoba dyżurna|kierownik|kierowniczka) potwierdził[ao]? (?P<event>wymianę|ustawienie) (?P<object>{_TOPIC})"
_HOURS_PRINTED = rf"(?P<location>w papierowej ulotce|w rozkładzie papierowym) (?:nadal podano|wciąż widnieje) (?P<hour>{_TIME})"


def _opening_status(text: _Turn, previous: _Turn) -> str | None:
    slots = {"old": _HOURS_OLD, "new": _HOURS_NEW, "pending": _HOURS_UNCONFIRMED}
    initial = text.bind(**slots)
    base = initial or previous.bind(**slots)
    if base is None:
        return None
    new = base["new"]
    pending_obj = base["pending"]["object"]
    event = "ustawienie" if new["change"] else "wymianę"
    obj = new["thing"] or new["object"]
    hour = new["new_hour"] or new["hour"]
    old_hour = base["old"]["hour"]
    if bool(pending_obj) != bool(new["change"]) or (
        pending_obj and obj.casefold() != pending_obj.casefold()
    ):
        return None
    if initial:
        return (
            f"Obowiązuje godzina {old_hour}. Godzina {hour} zacznie obowiązywać "
            f"po potwierdzeniu, że wykonano {event} {obj}."
        )
    facts = text.bind(report=_HOURS_REPORTED, printed=_HOURS_PRINTED)
    if not facts:
        return None
    report, printed = facts["report"], facts["printed"]
    observed = report["object"].casefold()
    if report["event"].casefold() != event or (
        observed != obj.casefold() and not obj.casefold().startswith(observed + " ")
    ):
        return None
    return (
        f"{_sentence(report[0])} Obowiązuje godzina {hour}. "
        f"{printed['location'].capitalize()} nadal podano {printed['hour']}."
    )


_CALLBACK_REQUEST = (
    rf"zgłoszono pytanie do (?P<department>działu {_TOPIC}?) (?P<day>{_DAY})"
    rf"|(?P<first_day>{_DAY}) wysłano prośbę o kontakt z (?P<unit>działem {_TOPIC})"
)
_CALLBACK_UNASSIGNED = r"nie ma chętnego do oddzwonienia|nie podpisano osoby do oddzwonienia i nie ma dowodu rozmowy"
_CALLBACK_REPORT = rf"{_DAY} {_NAME} (?:zadzwonił[ao]? i zostawił[ao]? wiadomość|zostawił[ao]? wiadomość po próbie połączenia)"
_CALLBACK_NO_ANSWER = r"(?:odpowiedzi jeszcze brak|bez odpowiedzi odbiorcy)"


def _callback_status(text: _Turn, previous: _Turn) -> str | None:
    slots = {"request": _CALLBACK_REQUEST, "waiting": _CALLBACK_UNASSIGNED}
    if current := text.bind(**slots):
        return f"{_sentence(current['request'][0])} Brak osoby do oddzwonienia i potwierdzenia połączenia."
    if previous.bind(**slots) and (
        event := text.bind(report=_CALLBACK_REPORT, answer=_CALLBACK_NO_ANSWER)
    ):
        return f"{_sentence(event['report'][0])} Odpowiedzi jeszcze nie ma."
    return None


_DUTY_ATTR = r"(?:(?:poniedziałkow|wtorkow|środow|czwartkow|piątkow|niedzieln)[eąy]|sobotni(?:e|ą)?)"
_DUTY_INTEREST = (
    rf"(?P<actor>{_NAME}) (?:zapisał[ao]? się jako chętn[ya]|zgłosił[ao]? chęć) na "
    rf"{_DUTY_ATTR} (?:pakowanie|dyżur|zmianę)"
)
_DUTY_EMPTY = rf"(?:w grafiku nic przy (?P<pronoun>nim|niej) nie ma|grafik nie zawiera wpisu dla (?P<person>{_NAME}))"
_DUTY_ASSIGNMENT = (
    rf"(?P<source>brygadzistka|brygadzista|koordynator|koordynatorka) (?P<entered>wpisał[ao]?) "
    rf"(?P<actor>{_NAME})(?: do grafiku)? (?P<day>{_DAY}) (?:o|na) (?P<hour>{_TIME})"
)
_DUTY_OPEN = (
    rf"(?P<actor>{_NAME}) nie (?:potwierdził[ao]?|zaakceptował[ao]? przydziału)"
)
_DUTY_ACCEPTED = rf"(?P<actor>{_NAME}) (?:potwierdził[ao]?|zaakceptował[ao]?) przydział"


def _case_forms(name: str) -> set[str]:
    source = name.casefold()
    if source.endswith("a"):
        stem = source[:-1]
        return {
            source,
            stem + "ę",
            stem + ("i" if stem.endswith(("k", "g", "l", "j")) else "y"),
        }
    return {source, source + "a"}


def _shift_status(text: _Turn, previous: _Turn) -> str | None:
    slots = {"interest": _DUTY_INTEREST, "register": _DUTY_EMPTY}
    initial = text.bind(**slots)
    details = initial or previous.bind(**slots)
    if details is None:
        return None
    name = details["interest"]["actor"]
    mentioned = details["register"]["person"]
    if mentioned and mentioned.casefold() not in _case_forms(name):
        return None
    if initial:
        return f"{_sentence(details['interest'][0])} W grafiku brak przydziału."
    update = text.bind(assigned=_DUTY_ASSIGNMENT, pending=_DUTY_OPEN)
    accepted = text.bind(assigned=_DUTY_ASSIGNMENT, pending=_DUTY_ACCEPTED)
    parts = update or accepted
    if (
        parts is None
        or parts["assigned"]["actor"].casefold() not in _case_forms(name)
        or parts["pending"]["actor"].casefold() != name.casefold()
    ):
        return None
    status = (
        "Przydział potwierdzono."
        if accepted
        else "Przydział nadal czeka na potwierdzenie tej osoby."
    )
    assigned = parts["assigned"]
    return (
        f"{assigned['source'].capitalize()} {assigned['entered']} "
        f"{assigned['actor']} do grafiku {assigned['day']} o {assigned['hour']}. {status}"
    )


_RETURNED_FORM = (
    rf"(?P<actor>inspektorka|inspektor|kontrolerka|kontroler) zwrócił[ao]? "
    rf"(?P<doc>deklarację|formularz) z powodu błędnego (?P<field>{_TOPIC})"
)
_CORRECTIVE_GATE = r"(?:wymaga się skorygowania i ponownego podpisu|do odbioru upoważnia dopiero poprawka i powtórny podpis)"
_CORRECTED_FIELD = (
    rf"(?:zmieniono (?P<short>numer|kod) w (?P<doc>deklaracji|formularzu)|"
    rf"w (?P<first_doc>deklaracji|formularzu) poprawiono (?P<full>{_TOPIC}))"
)
_SIGNATURE_PENDING = (
    r"(?:ponownego podpisu jeszcze nie ma|powtórnego podpisu wciąż brak)"
)
_FORM_DOCS = {"deklarację": "deklaracji", "formularz": "formularzu"}


def _correction_status(text: _Turn, previous: _Turn) -> str | None:
    first_slots = {"reported": _RETURNED_FORM, "gate": _CORRECTIVE_GATE}
    if initial := text.bind(**first_slots):
        return f"{_sentence(initial['reported'][0])} Do odbioru potrzebna jest korekta i ponowny podpis."
    original = previous.bind(**first_slots)
    changed = text.bind(correction=_CORRECTED_FIELD, pending=_SIGNATURE_PENDING)
    if original is None or changed is None:
        return None
    previous_form, correction = original["reported"], changed["correction"]
    doc = correction["doc"] or correction["first_doc"]
    field = correction["short"] or correction["full"]
    if doc.casefold() != _FORM_DOCS[previous_form["doc"].casefold()]:
        return None
    initial_head, _, initial_tail = previous_form["field"].casefold().partition(" ")
    update_head, _, update_tail = field.casefold().partition(" ")
    normalized_head = {"numeru": "numer", "kodu": "kod"}.get(initial_head, initial_head)
    if update_head != normalized_head or (
        not correction["short"] and update_tail != initial_tail
    ):
        return None
    return f"{_sentence(correction[0])} Wciąż brakuje ponownego podpisu, więc odbiór pozostaje otwarty."


_PLAN_GATE = (
    rf"(?:plan zakładał (?P<planned>{_TOPIC}?) (?P<day>{_DAY}) po sprawdzeniu (?P<condition>kluczy|licznika)"
    rf"|(?P<subject>udostępnienie {_TOPIC}?) planowane na (?P<when>poniedziałek|wtorek|środę|czwartek|piątek|sobotę|niedzielę) po sprawdzeniu (?P<check>kluczy|licznika))"
)
_PLAN_MISSING = r"(?:kluczy nie sprawdzono|sprawdzenie licznika jeszcze się nie odbyło)"
_CHECKED = r"(?:klucze sprawdzono|licznik jest już sprawdzony)"
_POSTPONED = (
    rf"(?:(?P<actor>{_ROLES}) przełożył[ao]? (?P<subject>udostępnienie(?: {_TOPIC}?)?) na później bez daty"
    rf"|bez nowej daty (?P<source>{_ROLES}) odłożył[ao]? (?P<action>udostępnienie(?: {_TOPIC})?))"
)


def _planned_access(text: _Turn, previous: _Turn) -> str | None:
    slots = {"plan": _PLAN_GATE, "check": _PLAN_MISSING}
    initial = text.bind(**slots)
    base = initial or previous.bind(**slots)
    if base is None:
        return None
    plan = base["plan"]
    action = plan["planned"] or plan["subject"]
    needed = plan["condition"] or plan["check"]
    if needed.casefold() not in base["check"][0].casefold():
        return None
    if initial:
        return f"{plan[0][0].upper() + plan[0][1:]}, a {base['check'][0].lower()}."
    update = text.bind(confirmed=_CHECKED, postponed=_POSTPONED)
    if update is None:
        return None
    moved = update["postponed"]["subject"] or update["postponed"]["action"]
    required_check = "klucze" if needed.casefold() == "kluczy" else "licznik"
    if required_check not in update["confirmed"][0].casefold() or (
        moved.casefold() != action.casefold() and moved.casefold() != "udostępnienie"
    ):
        return None
    return f"{update['confirmed'][0].capitalize()}, ale {update['postponed'][0][0].lower() + update['postponed'][0][1:]}."


_SIGNATURE_FIELDS = (
    rf"w (?:formularzu|dokumencie|protokole) (?:jest|są|przewidziano) "
    rf"(?:pole podpisu|pola podpisów) (?P<first>{_NAME}) (?:i|oraz) (?P<second>{_NAME})"
)
_FIELD_FILLED = rf"(?:wypełniono|uzupełniono) (?:(?:tylko|jedynie|wyłącznie) )?pole(?: podpisu)? (?P<role>{_NAME})"
_COPY_WITHOUT_FIELDS = (
    r"(?:(?:formularz|dokument|protokół) (?:się uszkodził|uległ uszkodzeniu|został zniszczony)|"
    r"oryginał (?:odłożono|zarchiwizowano|wycofano))"
    r",? (?:a )?do (?:nowego|nowej kopii) przepisano (?:tylko|jedynie|wyłącznie) (?P<field>adres|datę|numer)"
)
_SIGNATURE_QUERY = re.compile(
    r"co (?:jest|pozostaje) udokumentowane(?: o obu dokumentach)?|"
    r"co (?:nadal )?wiadomo o (?:podpisach|podpisie w oryginale i o kopii)|"
    r"jaki jest stan podpisów",
    re.I,
)


def _signature_copy(current: _Turn, previous: _Turn) -> str | None:
    if not _SIGNATURE_QUERY.fullmatch(current.request):
        return None
    slots = {"fields": _SIGNATURE_FIELDS, "filled": _FIELD_FILLED}
    initial = current.bind(**slots)
    facts = initial or previous.bind(**slots)
    if facts is None:
        return None
    known = facts["filled"]["role"].casefold()
    others = [
        facts["fields"][key]
        for key in ("first", "second")
        if facts["fields"][key].casefold() != known
    ]
    if len(others) != 1:
        return None
    preserved = (
        f"W oryginale wypełniono pole podpisu {facts['filled']['role']}. "
        f"Brak potwierdzenia wypełnienia pola podpisu {others[0]}."
    )
    if initial:
        return preserved
    if update := re.fullmatch(_COPY_WITHOUT_FIELDS, " ".join(current.clauses), re.I):
        return (
            f"{preserved} Do nowego dokumentu przepisano tylko {update['field']}. "
            "Podpisów do niego nie przeniesiono."
        )
    return None


_PLANNED_MARKING = (
    rf"{_NAME} miały otrzymać etykiety (?:rano|przed południem|po południu|wieczorem)"
)
_ASSIGNEE_ONLY = r"w (?:kartach|dzienniku|rejestrze) (?:zapisano|wpisano|wskazano) tylko osobę odpowiedzialną"
_MARKING_PROOF = rf"(?:sygnowany rejestr|podpisany (?:wpis|protokół)) (?:odnotował|potwierdza) naklejenie (?:etykiet )?dla serii (?P<batch>{_NAME})"
_PLAN_STATUS_QUERY = re.compile(
    r"(?:jaki (?:status|stan) wpisać|co wpis(?:ać|ujemy) w statusie)", re.I
)


_MARKING_WITHDRAWAL = re.compile(
    rf"(?:podpisany )?wpis (?:o naklejeniu )?dla serii (?P<batch>{_NAME}) "
    r"(?:wycofano|unieważniono)(?: jako błędny)?",
    re.I,
)
_MARKING_NEGATION = re.compile(
    rf"etykiet dla serii (?P<batch>{_NAME}) nie naklejono", re.I
)
_UNSCOPED_MARKING_WITHDRAWAL = re.compile(
    r"\b(?:wpis|protokół)\b[^.!?]{0,120}\b(?:wycofan\w*|unieważnion\w*)\b",
    re.I,
)


def _previous_marking_proofs(
    earlier: Sequence[str], batch: str
) -> dict[str, str] | None:
    confirmed: dict[str, str] = {}
    for text in earlier:
        for clause in _END.split(text):
            if proof := re.fullmatch(_MARKING_PROOF, clause, re.I):
                name = proof["batch"]
                confirmed[name.casefold()] = name
            elif withdrawal := _MARKING_WITHDRAWAL.fullmatch(
                clause
            ) or _MARKING_NEGATION.fullmatch(clause):
                confirmed.pop(withdrawal["batch"].casefold(), None)
            elif confirmed and _UNSCOPED_MARKING_WITHDRAWAL.search(clause):
                return None
    confirmed.pop(batch.casefold(), None)
    return confirmed


def _marking_status(
    current: _Turn, previous: _Turn, earlier: Sequence[str]
) -> str | None:
    roles = {"plan": _PLANNED_MARKING, "assignment": _ASSIGNEE_ONLY}
    if (initial := current.bind(**roles)) and _PLAN_STATUS_QUERY.fullmatch(
        current.request
    ):
        return (
            f"{_sentence(initial['plan'][0])} {_sentence(initial['assignment'][0])} "
            "Brak potwierdzenia naklejenia etykiet."
        )
    if not (previous.bind(**roles) and _PLAN_STATUS_QUERY.fullmatch(previous.request)):
        return None
    update = current.bind(proof=_MARKING_PROOF)
    if update is None:
        return None
    batch = update["proof"]["batch"]
    if not re.fullmatch(
        rf"podaj stan {re.escape(batch)} i (?:reszty|pozostałych serii)",
        current.request,
        re.I,
    ):
        return None
    confirmed = _previous_marking_proofs(earlier, batch)
    if confirmed is None:
        return None
    status = _sentence(update["proof"][0])
    if confirmed:
        series = ", ".join(confirmed.values())
        return (
            f"{status} Wcześniejsze podpisane wpisy potwierdzają naklejenie etykiet "
            f"dla serii {series}. Brak potwierdzenia dla serii bez podpisanego wpisu."
        )
    return f"{status} Brak potwierdzenia naklejenia etykiet w pozostałych seriach."


_READY_REPORT = rf"(?P<source>{_NAME}) (?:podał[ao]?|zgłosił[ao]?), że (?P<item>{_TOPIC}?) przygotowano"
_HANDOVER_KEY = (
    r"(?:magazyn|skład|portiernia) "
    r"(?:(?P<issued>odnotował[ao]?|potwierdził[ao]?) wydanie|"
    r"nie (?:odnotował[ao]?|potwierdził[ao]?) wydania) klucza"
)
_READY_UPDATE = rf"(?P<source>{_NAME}) prostuje: (?:miał[ao]? na myśli|chodziło o) (?P<item>{_TOPIC})"
_READY_QUERY = re.compile(
    r"co (?:teraz )?wiadomo(?: teraz)?"
    r"(?: o (?:gotowości|przygotowaniu)(?: i o kluczu)?)?",
    re.I,
)


def _readiness_status(current: _Turn, previous: _Turn) -> str | None:
    if not _READY_QUERY.fullmatch(current.request):
        return None
    roles = {"report": _READY_REPORT, "key": _HANDOVER_KEY}
    initial = current.bind(**roles)
    original = initial or previous.bind(**roles)
    if original is None:
        return None
    report = original["report"]
    item = report["item"]
    if initial is None:
        update = current.bind(correction=_READY_UPDATE)
        if not update or not _same_groups(report, update["correction"], "source"):
            return None
        item = update["correction"]["item"]
    key = original["key"]
    separation = (
        " Wydanie klucza nie potwierdza przygotowania." if key["issued"] else ""
    )
    confirmation = (
        " Brak niezależnego potwierdzenia przygotowania." if initial is None else ""
    )
    return (
        f"{report['source'].capitalize()} podaje, że {item} przygotowano. "
        f"{_sentence(key[0])}{separation}{confirmation}"
    )


_READY_FOR_PICKUP = (
    rf"(?P<source>{_NAME}) "
    rf"(?:(?:napisał[ao]?|podał[ao]?|zgłosił[ao]?)(?: w wiadomości)?, że "
    rf"(?P<claim>do odbioru przygotowano|zabrać można)|zgłosił[ao]? przygotowanie) "
    rf"(?P<item>{_TOPIC})"
)
_PICKUP_PROTOCOL_PENDING = (
    r"(?:protokołu odbioru (?:jeszcze )?nie (?:pokazano|przedstawiono|okazano)|"
    r"brakuje protokołu (?:jej |jego )?odbioru|potwierdzenia odbioru dotychczas nie było)"
)
_PICKUP_CORRECTION = (
    rf"(?P<source>{_NAME}) (?:prostuje|koryguje|sprostował[ao]?)"
    rf"(?:(?::|, że) (?:miał[ao]? na myśli|chodziło o|chodzi o) (?P<item>{_TOPIC})|"
    rf" (?:barwę|kolor): (?P<subject>{_NAME}) jest (?P<color>{_NAME}))"
)
_SEPARATE_WORK = (
    rf"(?:(?:osobno|w osobnym (?:zapisie|wpisie)) "
    rf"(?:odnotowano|potwierdzono|zapisano)|(?:niezależny|odrębny) "
    rf"(?:formularz|wpis|zapis) (?:odnotowuje|potwierdza|wskazuje)) "
    rf"(?P<event>{_TOPIC})"
)
_PICKUP_EVENT = re.compile(r"\b(?:odbiór|odbioru|odebra\w*)\b", re.I)
_PICKUP_STATUS_QUESTION = re.compile(
    r"jak opisać stan|jaki jest stan|co wiadomo|podaj zakres każdej informacji|"
    r"co potwierdza każdy z zapisów",
    re.I,
)
_PICKUP_ITEM_QUESTION = re.compile(
    rf"co (?:wiadomo|można powiedzieć) o (?P<item>{_NAME})", re.I
)
_PICKUP_REQUEST_FIELDS = (
    re.compile(r"(?:sprostowan[ąe] )?(?:relację|zgłoszenie)|treść relacji", re.I),
    re.compile(
        r"(?:potwierdzony|udokumentowany) (?:zapis|wpis|fakt)|(?:treść )?zapisu", re.I
    ),
    re.compile(r"(?:stan|status|potwierdzenie) odbioru", re.I),
)


def _requests_pickup_evidence(request: str) -> bool:
    if _PICKUP_STATUS_QUESTION.fullmatch(request):
        return True
    verb, _, details = request.partition(" ")
    if verb.casefold() not in {"wskaż", "wymień", "podaj", "oddziel", "wyodrębnij"}:
        return False
    fields = re.split(r",\s*| (?:i|oraz|od) (?:podaj )?", details, flags=re.I)
    return len(fields) == len(_PICKUP_REQUEST_FIELDS) and all(
        any(pattern.fullmatch(field) for field in fields)
        for pattern in _PICKUP_REQUEST_FIELDS
    )


def _pickup_initial_question(request: str, item: str) -> bool:
    if _requests_pickup_evidence(request):
        return True
    query = _PICKUP_ITEM_QUESTION.fullmatch(request)
    if query is None:
        return False
    noun = item.casefold().split()[-1]
    if noun.endswith(("kę", "ki")):
        noun = noun[:-2] + "ce"
    return query["item"].casefold() == noun


def _corrected_pickup_report(
    report: re.Match[str], correction: re.Match[str]
) -> str | None:
    if not _same_groups(report, correction, "source"):
        return None
    if subject := correction["subject"]:
        if report["item"].casefold().split()[-1] not in _case_forms(subject):
            return None
        return _sentence(correction[0])
    claim = report["claim"] or "do odbioru przygotowano"
    return f"{correction['source'].capitalize()} prostuje relację: {claim} {correction['item']}."


def _pickup_color_item(report: re.Match[str], correction: re.Match[str]) -> str | None:
    color = correction["color"]
    if not color or not color.casefold().endswith(("a", "e", "y", "i")):
        return None
    adjective = color[:-1] + "ą" if color.endswith("a") else color
    noun = report["item"].split()[-1]
    return f"{adjective} {noun}"


def _readiness_for_pickup(current: _Turn, previous: _Turn) -> str | None:
    slots = {"report": _READY_FOR_PICKUP, "pending": _PICKUP_PROTOCOL_PENDING}
    if initial := current.bind(**slots):
        if _pickup_initial_question(current.request, initial["report"]["item"]):
            return (
                f"{_sentence(initial['report'][0])} {_sentence(initial['pending'][0])}"
            )
        return None
    if not _requests_pickup_evidence(current.request) or not (
        origin := previous.bind(**slots)
    ):
        return None
    confirmed = current.bind(correction=_PICKUP_CORRECTION, receipt=_PICKUP_RECEIPT)
    update = confirmed or current.bind(
        correction=_PICKUP_CORRECTION, work=_SEPARATE_WORK
    )
    if update is None:
        return None
    correction = update["correction"]
    corrected = _corrected_pickup_report(origin["report"], correction)
    if corrected is None:
        return None
    if confirmed:
        item = correction["item"] or _pickup_color_item(origin["report"], correction)
        receipt = confirmed["receipt"]
        if item and _genitive_object_matches(item, receipt["item"]):
            return f"{corrected} {_sentence(receipt[0])}"
        return None
    if _PICKUP_EVENT.search(update["work"]["event"]):
        return None
    return (
        f"{corrected} {_sentence(update['work'][0])} "
        "Brak protokołu potwierdzającego odbiór."
    )


_COMPONENT_REPORT = (
    rf"(?:serwisant|techniczka|technik|serwisantka) mówi, że (?P<done>{_TOPIC}?),? "
    rf"i (?:planuje|zamierza) (?:wymienić|zamontować|zainstalować) (?P<part>{_TOPIC})"
)
_DIARY_ONE = rf"(?:dziennik|rejestr) potwierdza (?P<done>{_TOPIC}?) tylko (?P<scope>[A-Z0-9]{{1,5}})"
_RELEASE = rf"(?:magazyn|skład) (?:potwierdził|odnotował) wydanie (?P<part>{_TOPIC})"


def _parts(text: str) -> tuple[str, ...]:
    return tuple(text.casefold().split())


def _released_component(current: _Turn, previous: _Turn) -> str | None:
    if not re.fullmatch(
        r"co (?:to )?rozstrzyga|co potwierdza wydanie", current.request, re.I
    ):
        return None
    initial = previous.bind(report=_COMPONENT_REPORT, proof=_DIARY_ONE)
    update = current.bind(release=_RELEASE)
    if initial is None or update is None:
        return None
    documented = initial["proof"]["scope"].casefold()
    planned = _parts(initial["report"]["part"])
    released = _parts(update["release"]["part"])
    reported_done = _parts(initial["report"]["done"])
    if (
        len(planned) != 2
        or len(released) != 2
        or not (
            released[0] == planned[0] + "u"
            or _case_forms(planned[0]) & _case_forms(released[0])
        )
        or planned[1] != released[1]
        or documented == planned[1]
        or not reported_done
        or documented != reported_done[-1]
    ):
        return None
    return (
        f"{_sentence(initial['proof'][0])} {_sentence(update['release'][0])} "
        "Wydanie części nie potwierdza wykonania montażu ani wymiany."
    )


_REPORTED_COLLECTION = rf"(?:dostawca|kurier|pracownik) (?:deklaruje|zgłasza) odbiór (?P<item>{_TOPIC}?) z (?P<place>{_NAME})"
_COLLECTION_LOCATIONS = {
    "parter": "parteru",
    "piętro": "piętra",
    "piwnicę": "piwnicy",
    "magazyn": "magazynu",
    "szatnię": "szatni",
}
_COLLECTION_CONFIRMED = (
    rf"(?:dziennik|rejestr) potwierdza (?P<place>{'|'.join(_COLLECTION_LOCATIONS)})"
)
_NEW_COLLECTION_CANCELLED = r"(?:dyspozytor|koordynator|koordynatorka) (?:anulował[ao]?|odwołał[ao]?) (?:kolejny|następny) odbiór(?: bez podania powodu| bez powodu)?"


def _retained_collection(current: _Turn, previous: _Turn) -> str | None:
    if not re.fullmatch(
        r"co (?:pozostaje|nadal jest) potwierdzone", current.request, re.I
    ):
        return None
    first = previous.bind(report=_REPORTED_COLLECTION, record=_COLLECTION_CONFIRMED)
    update = current.bind(cancelled=_NEW_COLLECTION_CANCELLED)
    if first is None or update is None:
        return None
    confirmed = _COLLECTION_LOCATIONS[first["record"]["place"].casefold()]
    reported = first["report"]
    if reported["place"].casefold() == confirmed:
        return None
    return (
        f"Nadal potwierdzony jest odbiór {reported['item']} z {confirmed}. "
        f"Odbiór z {reported['place']} pozostaje relacją. {_sentence(update['cancelled'][0])}"
    )


_HOURS = rf"{_TIME}\s*[-–—]\s*{_TIME}"
_POSTED_HOURS = rf"(?:na wejściu {_TOPIC}? ma podane|na tablicy (?:podano|widnieją)) (?P<hours>{_HOURS})"
_DRAFT_HOURS = rf"(?:edytowalny )?szkic (?:pokazuje|podaje|ma) (?P<hours>{_HOURS})"
_REVIEW_APPROVAL = r"szkic (?:zatwierdzono|zaakceptowano) (?:jedynie|tylko|wyłącznie) do (?:przeglądu|wglądu)"


def _posted_schedule(current: _Turn, previous: _Turn) -> str | None:
    if not re.fullmatch(
        r"jakie godziny podać (?:odwiedzającym|gościom|klientom)", current.request, re.I
    ):
        return None
    original = previous.bind(posted=_POSTED_HOURS, draft=_DRAFT_HOURS)
    update = current.bind(review=_REVIEW_APPROVAL)
    if original is None or update is None:
        return None
    return (
        f"Podaj opublikowane godziny {original['posted']['hours']}. "
        f"{_sentence(update['review'][0])} Brak potwierdzenia publikacji szkicu."
    )


_ATTENDANCE_PLAN = (
    rf"(?P<event>spotkanie|wizytę|pokaz|próbę) zaplanowano na (?P<time>{_TIME}),? "
    rf"pod warunkiem obecności (?P<role>{_NAME})"
)
_CHECK_AVAILABILITY = rf"(?P<actor>{_NAME}) miał[ao]? sprawdzić dostępność"
_ATTENDANCE_UPDATE = rf"(?P<actor>{_NAME}) potwierdził[ao]? (?P<fact>dostępność|obecność) (?P<role>{_NAME})"
_ATTENDANCE_QUERY = re.compile(
    r"jaki jest (?:aktualny )?status (?P<event>wizyty|spotkania|pokazu|próby)|zaktualizuj status",
    re.I,
)


_ATTENDANCE_EVENT_FORMS = {
    "wizytę": "wizyty",
    "spotkanie": "spotkania",
    "pokaz": "pokazu",
    "próbę": "próby",
    "odbiór": "odbioru",
    "zastępstwo": "zastępstwa",
}


def _attendance_status(current: _Turn, previous: _Turn) -> str | None:
    roles = {"plan": _ATTENDANCE_PLAN, "checker": _CHECK_AVAILABILITY}
    if re.fullmatch(
        r"co wiadomo o planie|jaki jest (?:aktualny )?plan", current.request, re.I
    ) and (first := current.bind(**roles)):
        return f"{_sentence(first['plan'][0])} {_sentence(first['checker'][0])}"
    query = _ATTENDANCE_QUERY.fullmatch(current.request)
    if query is None:
        return None
    first = previous.bind(**roles)
    updated = current.bind(check=_ATTENDANCE_UPDATE)
    if (
        first is None
        or updated is None
        or not _same_groups(first["checker"], updated["check"], "actor")
        or not _same_groups(first["plan"], updated["check"], "role")
    ):
        return None
    event = query["event"]
    if (
        event
        and event.casefold()
        != _ATTENDANCE_EVENT_FORMS[first["plan"]["event"].casefold()]
    ):
        return None
    check = updated["check"]
    if check["fact"].casefold() == "dostępność":
        status = "Potwierdzono dostępność. Brak potwierdzenia obecności."
    else:
        status = "Potwierdzono obecność. Brak potwierdzenia wykonania planu."
    return f"{_sentence(first['plan'][0])} {status}"


_PRESENCE_ROLE = rf"{_NAME}(?: {_NAME}){{0,2}}"
_RECORD_PREFIX = (
    r"(?:w (?:aktach|dokumentach|dzienniku|księdze|rejestrze|protokole|raporcie) )?"
)
_RECORDED = r"(?:potwierdzono|odnotowano|zapisano|stwierdzono)"
_RECORD_SOURCE = (
    r"(?:dziennik(?: wydawania)?|(?:podpisany )?protokół|raport|rejestr|wpis|"
    r"karta dyżuru|lista(?: obecności)?)"
)
_NAMED_RECORD = (
    rf"{_RECORD_SOURCE} "
    r"(?:potwierdza|potwierdził[ao]?|odnotowuje|odnotował[ao]?|wskazuje|pokazuje)"
)
_NAMED_RECORD_GAP = (
    rf"{_RECORD_SOURCE} (?:(?:nadal|jeszcze|dotąd) )?nie potwierdz(?:a|ił[ao]?)"
)
_PICKUP_RECEIPT = rf"{_NAMED_RECORD} odbiór (?P<item>{_TOPIC})"
_CONDITIONAL_DAY = (
    rf"{_NAME} (?:zgodził[ao]? się na|udzielił[ao]? zgody na|wyraził[ao]? zgodę na) "
    rf"(?P<event>{_TOPIC}?) (?P<day>{_DAY}) "
    rf"(?:tylko (?:przy|w)|pod warunkiem) obecności (?P<role>{_PRESENCE_ROLE})"
)
_ATTENDANCE_DAYS = {
    "w poniedziałek": ("poniedziałkowej", "poniedziałkowy"),
    "we wtorek": ("wtorkowej", "wtorkowy"),
    "w środę": ("środowej", "środowy"),
    "w czwartek": ("czwartkowej", "czwartkowy"),
    "w piątek": ("piątkowej", "piątkowy"),
    "w sobotę": ("sobotniej", "sobotni"),
    "w niedzielę": ("niedzielnej", "niedzielny"),
}
_ATTENDANCE_GENITIVE = "|".join(forms[0] for forms in _ATTENDANCE_DAYS.values())
_ATTENDANCE_PENDING = (
    rf"(?:jej |jego )?(?P<day>{_ATTENDANCE_GENITIVE}) obecności (?:jeszcze )?nie potwierdzono|"
    rf"nie potwierdzono (?:jeszcze )?(?P<adjective>{_ATTENDANCE_GENITIVE}) obecności (?P<role>{_PRESENCE_ROLE})"
)
_CONDITIONAL_STATUS_QUERY = re.compile(
    r"co (?:już )?(?:ustalono|wiadomo|jest ustalone|"
    r"(?:można|możemy) (?:zapisać|potwierdzić|powiedzieć)|da się ustalić|jest pewne)"
    rf"(?: w sprawie (?P<event>{_TOPIC})| o (?:zgodzie|warunku))?|"
    r"jaki jest (?:status|stan)(?: zgody)?|jak (?:wygląda stan zgody|opisać stan)",
    re.I,
)
_CONDITION_QUESTION = re.compile(r"\bwarun(?:ek|ku|kowi|kiem)\b", re.I)
_CONDITION_STATUS = re.compile(
    r"\b(?:spełni\w*|odnotow\w*|potwierdz\w*|rozstrzyg\w*|wiadomo|mówi|wynika|dowód|opisać)\b",
    re.I,
)
_EXECUTION_QUESTION = re.compile(
    r"\b(?:i (?:czy|o) |i (?:sam\w*|wykonaniu|wydania|przekazania|otwarcia)\b|"
    r"czy mamy dowód|wykonaniu|czy jest dowód)\b",
    re.I,
)
_PROOF_REQUESTED = re.compile(
    rf"\b(?:mamy|jest) dowód (?P<proof>{_TOPIC}?)(?= (?:i|oraz) czy\b|$)", re.I
)
_CONDITIONAL_TIME = (
    rf"{_NAME} zgodził[ao]? się (?P<action>{_TOPIC}?) (?:od|o) (?P<event_time>{_TIME}),? "
    rf"(?:(?:o ile|jeśli|pod warunkiem że) "
    rf"(?:(?P<role>{_PRESENCE_ROLE}) będzie (?:na miejscu o (?P<time>{_TIME})|przy tym obecn[ya])|"
    rf"będzie przy tym (?P<event_role>{_PRESENCE_ROLE}))|"
    rf"pod warunkiem obecności (?P<genitive_role>{_PRESENCE_ROLE}))"
)
_TIME_PENDING = (
    rf"{_RECORD_PREFIX}(?:protokołu obecności i (?P<unrecorded>{_TOPIC}?) (?:jeszcze )?nie ma|"
    rf"(?:(?:dotąd )?brak(?:uje)? potwierdzenia|nie ma potwierdzenia|"
    rf"(?:jeszcze )?nie potwierdzono|{_NAMED_RECORD_GAP}(?: jeszcze)?)"
    rf"(?: (?:jej |jego )?obecności(?: (?!(?:ani|i) )(?P<role>{_PRESENCE_ROLE}?))?"
    rf"(?: (?:ani|i) (?P<event>{_TOPIC}))?)?)"
)
_WHEN = rf"(?:{_DAY}|o {_TIME})"
_ATTENDANCE_PROOF = (
    rf"(?:{_RECORD_PREFIX}(?:(?P<first>{_WHEN}) )?{_RECORDED}|{_NAMED_RECORD}) "
    rf"(?:(?P<absence>nie)?obecność|udział) (?P<role>{_PRESENCE_ROLE}?)(?: (?P<last>{_WHEN}))?"
)
_ATTENDANCE_ACCOUNT = (
    rf"(?:{_RECORD_PREFIX}(?:jest potwierdzenie|{_RECORDED})|{_NAMED_RECORD}), że "
    rf"(?P<person>{_PRESENCE_ROLE}?) (?P<absence>nie )?był[ao]? obecn[ya] (?P<last>{_WHEN})"
)
_ARRIVAL_ACCOUNT = (
    rf"{_PRESENCE_ROLE} (?:(?:potwierdził[ao]?|zgłosił[ao]?) (?:przyjście|przybycie)|"
    rf"(?:stwierdził[ao]?|podał[ao]?|zgłosił[ao]?), że (?:dotarł[ao]?|przyszedł|przyszła)) o {_TIME}"
)
_RECORDED_EVENT = (
    rf"(?:(?:{_RECORD_PREFIX}{_RECORDED}|(?:osobny )?{_NAMED_RECORD}) "
    rf"(?:już )?(?P<absence>brak |niewykonanie )?|(?P<unconfirmed>{_NAMED_RECORD_GAP}) )"
    rf"(?P<event>{_TOPIC})"
)
_EXECUTION_NOT_CONFIRMED = "Brak potwierdzenia, że zdarzenie się odbyło."
_ACTION_EVENTS = {
    "wydać": ("wydanie", "wydania"),
    "podać": ("podanie", "podania"),
    "otworzyć": ("otwarcie", "otwarcia"),
    "przekazać": ("przekazanie", "przekazania"),
    "zastąpić": ("zastępstwo", "zastępstwa"),
}


def _conditional_event_matches(event: str, scope: str | None) -> bool:
    if scope is None:
        return True
    if event.casefold() == scope.casefold():
        return True
    noun, _, rest = event.casefold().partition(" ")
    noun_forms = {noun, _ATTENDANCE_EVENT_FORMS.get(noun, "")}
    if noun.endswith("nie"):
        noun_forms.add(noun[:-1] + "a")
    if noun.endswith("cję"):
        noun_forms.add(noun[:-1] + "i")
    return any(
        scope.casefold() == f"{form} {rest}".rstrip() for form in noun_forms if form
    )


def _attendance_role_matches(nominative: str, genitive: str) -> bool:
    def genitive_forms(word: str) -> set[str]:
        forms = _case_forms(word)
        if word.endswith("a"):
            forms.add(word[:-1] + "ej")
        if word.endswith("y"):
            forms.add(word[:-1] + "ego")
        return forms

    subject, object_ = nominative.casefold().split(), genitive.casefold().split()
    return len(subject) == len(object_) and all(
        required in genitive_forms(word)
        for word, required in zip(subject, object_, strict=True)
    )


def _attendance_when(raw: str) -> str:
    value = raw.casefold()
    if value.startswith("o "):
        return "o " + value[2:].zfill(5)
    return value


@dataclass(frozen=True)
class _ConditionalConsent:
    approval: str
    pending: str
    event: str
    execution_gap: str
    role: str
    when: str
    genitive: bool
    missing: str
    event_evidence: tuple[str, ...] = ()


def _feminine_object_genitive(subject: str) -> str:
    """Rebind a regular accusative object to the explicit genitive event record."""
    words = subject.split()
    for index, word in enumerate(words):
        if word.endswith("ą"):
            continue
        if not word.endswith("ę"):
            break
        stem = word[:-1]
        regular_ending = "i" if stem.endswith(("g", "j", "k")) else "y"
        ending = "" if stem.endswith("i") else regular_ending
        agreement = [
            adjective[:-1] + ("iej" if adjective.endswith(("gą", "ką")) else "ej")
            for adjective in words[:index]
        ]
        return " ".join([*agreement, stem + ending, *words[index + 1 :]])
    return subject


def _genitive_object_matches(original: str, observed: str) -> bool:
    """Compare every word, allowing inflection in the direction used by the proof."""
    base, proof = original.casefold(), observed.casefold()
    if proof in {base, _feminine_object_genitive(base)}:
        return True
    item, scope = base.split(), proof.split()
    if len(item) != len(scope):
        return False
    noun, recorded_noun = item[-1], scope[-1]
    forms = {noun}
    if noun.endswith(("o", "e")):
        forms.add(noun[:-1] + "a")
    elif re.fullmatch(_NAME, noun) and noun[-1] not in "aeiouyąęó":
        forms.update({noun + "a", noun + "u"})
        if noun.endswith("ek"):
            forms.add(noun[:-2] + "ka")
    if recorded_noun not in forms:
        return False
    return all(
        before == after
        or (
            before.endswith(("y", "i", "e"))
            and after == before[:-1] + ("iego" if before.endswith("i") else "ego")
        )
        for before, after in zip(item[:-1], scope[:-1], strict=True)
    )


def _timed_event(
    action: str, pending_event: str | None
) -> tuple[str, str, tuple[str, ...]]:
    verb, _, subject = action.partition(" ")
    group = _ACTION_EVENTS.get(verb.casefold())
    if group is None:
        return action, _EXECUTION_NOT_CONFIRMED, ()
    event, genitive = group
    if verb.casefold() == "zastąpić":
        return event, "Brak potwierdzenia, że doszło do zastępstwa.", (event, genitive)
    item = (
        subject[:-2] + "ka"
        if subject.endswith("ek")
        else _feminine_object_genitive(subject)
    )
    if pending_event:
        event_form, _, object_form = pending_event.partition(" ")
        if event_form.casefold() in group and _genitive_object_matches(
            subject, object_form
        ):
            item = object_form
    subject = item
    event = f"{event} {subject}"
    genitive = f"{genitive} {subject}"
    return (
        event,
        f"Brak potwierdzenia {genitive}.",
        (
            event.casefold(),
            genitive.casefold(),
        ),
    )


def _initial_conditional_consent(turn: _Turn) -> _ConditionalConsent | None:
    if parts := turn.bind(approval=_CONDITIONAL_DAY, pending=_ATTENDANCE_PENDING):
        consent, pending = parts["approval"], parts["pending"]
        day = consent["day"].casefold()
        pending_day = pending["day"] or pending["adjective"]
        if pending_day.casefold() != _ATTENDANCE_DAYS[day][0]:
            return None
        if pending["role"] and not _same_groups(consent, pending, "role"):
            return None
        return _ConditionalConsent(
            _sentence(consent[0]),
            _sentence(pending[0]),
            consent["event"],
            _EXECUTION_NOT_CONFIRMED,
            consent["role"],
            day,
            True,
            f"obecności {consent['role']} {day}",
        )

    return _initial_timed_consent(turn)


def _initial_timed_consent(turn: _Turn) -> _ConditionalConsent | None:
    if parts := turn.bind(approval=_CONDITIONAL_TIME, pending=_TIME_PENDING):
        consent, pending = parts["approval"], parts["pending"]
        raw_time = consent["time"] or consent["event_time"]
        genitive_role = consent["genitive_role"]
        role = genitive_role or consent["role"] or consent["event_role"]
        pending_event = pending["event"] or pending["unrecorded"]
        event, gap, evidence = _timed_event(consent["action"], pending_event)
        pending_role = pending["role"]
        if (
            pending_role
            and not (
                pending_role.casefold() == role.casefold()
                if genitive_role
                else _attendance_role_matches(role, pending_role)
            )
        ) or (
            pending_event
            and not _conditional_event_matches(event, pending_event)
            and pending_event.casefold() not in evidence
            and not (
                pending["unrecorded"]
                and any(
                    item.startswith(pending_event.casefold() + " ") for item in evidence
                )
            )
        ):
            return None
        return _ConditionalConsent(
            _sentence(consent[0]),
            f"Brak potwierdzenia obecności o {raw_time}.",
            event,
            gap,
            role,
            f"o {raw_time}",
            bool(genitive_role),
            f"obecności wymaganej osoby o {raw_time}",
            evidence,
        )
    return None


def _requested_attendance_period(request: str) -> set[str]:
    days = {
        day
        for day, forms in _ATTENDANCE_DAYS.items()
        if re.search(rf"\b(?:{'|'.join(forms)})\b", request, re.I)
    }
    periods = re.findall(rf"\b(?:{_DAY}|{_TIME})\b", request, re.I)
    return days | {_attendance_when(p if " " in p else f"o {p}") for p in periods}


def _matched_attendance_evidence(
    condition: _ConditionalConsent, proof: re.Match[str]
) -> bool:
    periods = [
        value for key in ("first", "last") if (value := proof.groupdict().get(key))
    ]
    if {_attendance_when(value) for value in periods} != {
        _attendance_when(condition.when)
    }:
        return False
    person = proof.groupdict().get("person")
    if condition.genitive:
        return (
            _attendance_role_matches(person, condition.role)
            if person
            else proof["role"].casefold() == condition.role.casefold()
        )
    return (
        person.casefold() == condition.role.casefold()
        if person
        else _attendance_role_matches(condition.role, proof["role"])
    )


def _recorded_execution(
    clause: str, condition: _ConditionalConsent
) -> re.Match[str] | None:
    record = re.fullmatch(_RECORDED_EVENT, clause, re.I)
    if record and (
        _conditional_event_matches(condition.event, record["event"])
        or record["event"].casefold() in condition.event_evidence
    ):
        return record
    return None


def _collect_attendance(
    current: _Turn, condition: _ConditionalConsent
) -> tuple[list[str], set[bool], set[bool], bool, list[str]]:
    evidence: list[str] = []
    attendance: set[bool] = set()
    execution: set[bool] = set()
    execution_gap_recorded = False
    unresolved: list[str] = []
    for clause in current.clauses:
        proof = re.fullmatch(_ATTENDANCE_PROOF, clause, re.I) or re.fullmatch(
            _ATTENDANCE_ACCOUNT, clause, re.I
        )
        if proof:
            evidence.append(_sentence(clause))
            if _matched_attendance_evidence(condition, proof):
                attendance.add(not bool(proof["absence"]))
        elif re.fullmatch(_ARRIVAL_ACCOUNT, clause, re.I):
            evidence.append(_sentence(clause))
        elif record := _recorded_execution(clause, condition):
            evidence.append(_sentence(clause))
            if record["unconfirmed"]:
                execution_gap_recorded = True
            else:
                execution.add(not bool(record["absence"]))
        else:
            unresolved.append(clause)

    return evidence, attendance, execution, execution_gap_recorded, unresolved


def _attendance_basis_index(evidence: list[str], condition: _ConditionalConsent) -> int:
    for index, text in enumerate(evidence):
        clause = text.removesuffix(".")
        proof = re.fullmatch(_ATTENDANCE_PROOF, clause, re.I) or re.fullmatch(
            _ATTENDANCE_ACCOUNT, clause, re.I
        )
        if (
            proof
            and not proof["absence"]
            and _matched_attendance_evidence(condition, proof)
        ):
            return index
    return 0


def _render_attendance(
    evidence: list[str],
    attendance: set[bool],
    execution: set[bool],
    unresolved: list[str],
    condition: _ConditionalConsent,
) -> None:
    if attendance == {True}:
        if False in execution or unresolved:
            evidence.append("Warunek obecności jest spełniony.")
        else:
            index = _attendance_basis_index(evidence, condition)
            evidence[index] = f"Tak. {evidence[index]}"
    elif attendance == {False}:
        evidence.append("Zapis o nieobecności potwierdza niespełnienie warunku.")
    elif attendance:
        evidence.append("Zapisy są sprzeczne. Spełnienie warunku wymaga wyjaśnienia.")
    elif not unresolved:
        evidence.append(
            f"Brak potwierdzenia {condition.missing}, więc zgoda pozostaje warunkowa."
        )


def _render_unresolved(
    evidence: list[str],
    unresolved: list[str],
    attendance: set[bool],
    condition: _ConditionalConsent,
) -> None:
    for item in unresolved:
        evidence.append(f"Podano: „{item}”.")
    evidence.append(
        f"Czy ten zapis potwierdza {condition.missing.replace('obecności ', 'obecność ', 1)}, "
        "czy dotyczy wykonania?"
        if not attendance
        else "Czy ten zapis dotyczy wykonania?"
    )


def _conditional_attendance_update(
    current: _Turn, condition: _ConditionalConsent
) -> str | None:
    request = current.request
    if not (_CONDITION_QUESTION.search(request) and _CONDITION_STATUS.search(request)):
        return None
    period = _requested_attendance_period(request)
    scope = _PROOF_REQUESTED.search(request)
    if period and period != {_attendance_when(condition.when)}:
        return None
    if scope and not _conditional_event_matches(condition.event, scope["proof"]):
        return None

    evidence, attendance, execution, execution_gap_recorded, unresolved = (
        _collect_attendance(current, condition)
    )
    _render_attendance(evidence, attendance, execution, unresolved, condition)
    if len(execution) > 1:
        evidence.append("Zapisy o wykonaniu są sprzeczne.")
    if unresolved:
        _render_unresolved(evidence, unresolved, attendance, condition)
        return " ".join(evidence)
    if (
        not execution
        and not execution_gap_recorded
        and (
            condition.event_evidence
            or attendance == {True}
            or _EXECUTION_QUESTION.search(request)
        )
    ):
        evidence.append(
            f"Brak dowodu {scope['proof']}." if scope else condition.execution_gap
        )
    return " ".join(evidence)


def _conditional_approval(current: _Turn, previous: _Turn) -> str | None:
    if condition := _initial_conditional_consent(current):
        query = _CONDITIONAL_STATUS_QUERY.fullmatch(current.request)
        if query and _conditional_event_matches(condition.event, query["event"]):
            initial = f"{condition.approval} {condition.pending}"
            return (
                f"{initial} {condition.execution_gap}"
                if condition.when.startswith("o ")
                else initial
            )
    if condition := _initial_conditional_consent(previous):
        return _conditional_attendance_update(current, condition)
    return None


_PLAN_AFTER_CONDITION = (
    rf"{_PRESENCE_ROLE} zaplanował[ao]? (?P<event>{_TOPIC}?) po (?P<condition>{_TOPIC})"
)
_PLAN_AFTER_PENDING = (
    rf"w (?:dzienniku|rejestrze) (?:nie ma (?:jeszcze )?ani|brak wpisu o) "
    rf"(?P<first>{_TOPIC}?),? (?:ani|i) (?P<second>{_TOPIC})"
)
_PLAN_EVENT_FORMS = {"przewozie": "przewozu", "przewóz": "przewozu"}


def _plan_event_key(expression: str) -> str:
    noun, _, scope = expression.casefold().partition(" ")
    noun = _PLAN_EVENT_FORMS.get(noun, noun)
    if noun.endswith(("nie", "niu", "nia", "cie", "ciu", "cia")):
        noun = noun[:-1] + "a"
    return f"{noun} {scope}".rstrip()


def _plan_status_question(request: str, condition: str, event: str) -> bool:
    if not _CONDITION_STATUS.search(request):
        return False
    if _CONDITIONAL_STATUS_QUERY.fullmatch(request):
        return True
    words = re.findall(r"[^\W\d_]+", request)
    return any(
        _plan_event_key(" ".join(words[index : index + len(key.split())])) == key
        for key in (condition, event)
        for index in range(len(words))
    )


def _plan_after_condition(current: _Turn, previous: _Turn) -> str | None:
    slots = {"plan": _PLAN_AFTER_CONDITION, "pending": _PLAN_AFTER_PENDING}
    initial = current.bind(**slots)
    origin = initial or previous.bind(**slots)
    if origin is None:
        return None
    plan, pending = origin["plan"], origin["pending"]
    condition = _plan_event_key(plan["condition"])
    event = _plan_event_key(plan["event"])
    if {condition, event} != {
        _plan_event_key(pending[key]) for key in ("first", "second")
    }:
        return None
    if initial:
        return (
            f"{_sentence(plan[0])} {_sentence(pending[0])}"
            if _CONDITIONAL_STATUS_QUERY.fullmatch(current.request)
            else None
        )
    if not _plan_status_question(current.request, condition, event):
        return None
    confirmed: set[str] = set()
    recorded: list[str] = []
    for clause in current.clauses:
        entry = re.fullmatch(_RECORDED_EVENT, clause, re.I)
        if entry is None or (item := _plan_event_key(entry["event"])) not in {
            condition,
            event,
        }:
            return None
        confirmed.add(item)
        recorded.append(_sentence(clause))
    for item in (condition, event):
        if item not in confirmed:
            recorded.append(f"Brak potwierdzenia {item}.")
    return " ".join(recorded)


_CONSENT_GIVEN = rf"(?P<actor>{_NAME}) zgodził[ao]? się na (?P<scope>{_TOPIC})"
_NOT_AGREED = rf"(?P<scope>{_TOPIC}) nie został[aoy]? uzgodnion[yae]"
_CONSENT_WITHDRAWAL = rf"(?P<actor>{_NAME}) (?:właśnie )?(?:cofnął|cofnęła|wycofał[ao]?) zgodę na (?P<scope>{_TOPIC})"
_CONSENT_QUESTIONS = re.compile(
    r"jaki jest (?:aktualny )?stan(?: (?:zgód|uzgodnień))?|"
    r"jakie (?:zgody|uzgodnienia) (?:pozostały|nadal obowiązują)|co (?:uzgodniono|nadal uzgodnione)",
    re.I,
)
_PHONE_CONSENT = frozenset({"telefon", "rozmowę przez telefon", "rozmowę telefoniczną"})


def _consent_scope(raw: str) -> str:
    scope = raw.casefold()
    return "telefon" if scope in _PHONE_CONSENT else scope


def _scoped_agreement(current: _Turn, previous: _Turn) -> str | None:
    if not _CONSENT_QUESTIONS.fullmatch(current.request):
        return None
    update = current.bind(withdrawal=_CONSENT_WITHDRAWAL)
    grants = (previous if update else current).bind(
        consent=_CONSENT_GIVEN, outside=_NOT_AGREED
    )
    if grants is None:
        return None
    consent, outside = grants["consent"], grants["outside"]
    scope = _consent_scope(consent["scope"])
    if scope == _consent_scope(outside["scope"]):
        return None
    if update is None:
        return (
            f"{_sentence(consent[0])} {_sentence(outside[0])} "
            "Brak potwierdzenia wykonania uzgodnionej czynności."
        )
    withdrawal = update["withdrawal"]
    if not _same_groups(consent, withdrawal, "actor") or scope != _consent_scope(
        withdrawal["scope"]
    ):
        return None
    return f"{_sentence(withdrawal[0])} {_sentence(outside[0])}"


_ACCOUNTS = rf"(?P<actor>{_NAME}) (?:mówi|twierdzi|podał[ao]?|zgłosił[ao]?), że (?P<claim>{_TOPIC})"
_ATTRIBUTED_RECORD = (
    rf"(?:podpisany )?(?:raport|protokół|rejestr) potwierdza {_TOPIC}?, "
    rf"(?:wykonan[ey]|przeprowadzon[ey]) przez (?P<recorded_actor>{_PRESENCE_ROLE})"
)


def _separate_account_and_record(current: _Turn, _previous: _Turn) -> str | None:
    if not re.fullmatch(
        r"kto ma udokumentowany (?:wynik|przegląd|odczyt)|"
        r"czyj (?:wynik|przegląd|odczyt) jest udokumentowany",
        current.request,
        re.I,
    ):
        return None
    parts = current.bind(account=_ACCOUNTS, record=_ATTRIBUTED_RECORD)
    if parts is None:
        return None
    return f"Relacja: {_sentence(parts['account'][0])} Wpis: {_sentence(parts['record'][0])}"


_COUNTED_ACCOUNT_REVISION = rf"(?P<actor>{_NAME}) (?:prostuje|sprostował[ao]?|koryguje|poprawił[ao]?) liczbę: (?P<claim>{_TOPIC})"
_ACCOUNT_RECORD = (
    rf"(?:formularz|protokół|rejestr|karta) potwierdza (?P<fact>{_TOPIC}?), "
    rf"(?:rubryka|pole) {_TOPIC}? (?:pozostaje|jest) pust[ae]"
)
_RETAINED_RECORD = rf"(?P<event>{_NAME}) w (?:formularzu|protokole|rejestrze|karcie) się nie zmienił[ao]?"
_COUNTED_ACTION = rf"(?:do {_NAME} )?(?P<action>{_NAME}) {_NUMBER} (?P<item>{_TOPIC})"


def _counts_same_object(before: str, after: str) -> bool:
    old, new = before.casefold().split(), after.casefold().split()
    return len(old) == len(new) and all(
        left == right
        or (left[:-1] == right[:-1] and left[-1] in "eiyaę" and right[-1] in "eiyaę")
        for left, right in zip(old, new, strict=True)
    )


_COUNTED_ACCOUNT_STATUS = re.compile(
    r"jaki jest (?:teraz |aktualnie )?stan(?: [^.!?]{2,105})?"
    r"|co (?:teraz |aktualnie )?wiadomo o [^.!?]{2,105}",
    re.I,
)


def _corrected_counted_account(current: _Turn, previous: _Turn) -> str | None:
    update = current.bind(account=_COUNTED_ACCOUNT_REVISION, retained=_RETAINED_RECORD)
    if update is None:
        initial = current.bind(account=_ACCOUNTS, record=_ACCOUNT_RECORD)
        if initial and re.search(r"\brelacj", current.request, re.I):
            return (
                f"{_sentence(initial['account'][0])} {_sentence(initial['record'][0])}"
            )
        return None
    if not _COUNTED_ACCOUNT_STATUS.fullmatch(current.request):
        return None
    initial = previous.bind(account=_ACCOUNTS, record=_ACCOUNT_RECORD)
    if initial is None:
        return None
    origin, change = initial["account"], update["account"]
    before = re.fullmatch(_COUNTED_ACTION, origin["claim"], re.I)
    after = re.fullmatch(_COUNTED_ACTION, change["claim"], re.I)
    if not (before and after and _same_groups(origin, change, "actor")):
        return None
    if not _same_groups(before, after, "action") or not _counts_same_object(
        before["item"], after["item"]
    ):
        return None
    record = initial["record"]
    if record["fact"].split()[0].casefold() != update["retained"]["event"].casefold():
        return None
    return f"Zgodnie z relacją: {_sentence(change[0])} {_sentence(record[0])}"


_CONDITIONAL_GRANT = (
    rf"(?P<actor>{_NAME}) (?:zgodził[ao]? się|wyraził[ao]? zgodę) na (?P<scope>{_TOPIC}?), "
    rf"(?:o ile|jeśli|pod warunkiem że) (?P<authority>{_NAME}) (?:to )?potwierdzi"
)
_GRANT_PENDING = rf"(?P<authority>{_NAME}) (?:(?:jeszcze|nadal|wciąż) )?(?:nie odpowiedział[ao]?|milczy)"
_GRANT_RETRACTION = (
    rf"(?P<actor>{_NAME}) (?:cofnął|cofnęła|wycofał[ao]?) (?:swoją )?zgodę"
)
_INDEPENDENT_RECORD = rf"w (?:rejestrze|protokole|formularzu|karcie) (?:jest |już )?(?:wpisan[yo]|zapisano|odnotowano) {_TOPIC}"


_GRANT_STATUS_QUERY = re.compile(
    r"co (?:(?:nadal |już )?wiadomo|jest (?:ustalone|udokumentowane))"
    r"(?: (?:o|po) [^.!?]{2,105})?"
    r"|co (?:się zmieniło|zmieniło się)(?: [^.!?]{2,105})?"
    r"|jaki jest (?:teraz |aktualny )?stan zgody",
    re.I,
)


def _conditional_grant_status(current: _Turn, previous: _Turn) -> str | None:
    if not _GRANT_STATUS_QUERY.fullmatch(current.request):
        return None
    initial = current.bind(
        grant=_CONDITIONAL_GRANT, pending=_GRANT_PENDING, record=_INDEPENDENT_RECORD
    )
    evidence = initial or previous.bind(
        grant=_CONDITIONAL_GRANT, pending=_GRANT_PENDING, record=_INDEPENDENT_RECORD
    )
    if evidence is None or not _same_groups(
        evidence["grant"], evidence["pending"], "authority"
    ):
        return None
    if initial:
        return " ".join(_sentence(row[0]) for row in evidence.values())
    change = current.bind(withdrawal=_GRANT_RETRACTION, pending=_GRANT_PENDING)
    if change is None or not (
        _same_groups(evidence["grant"], change["withdrawal"], "actor")
        and _same_groups(evidence["pending"], change["pending"], "authority")
    ):
        return None
    return (
        f"{_sentence(change['withdrawal'][0] + ' na ' + evidence['grant']['scope'])} "
        f"{_sentence(change['pending'][0])} {_sentence(evidence['record'][0])}"
    )


_ORDER_COUNT = (
    r"(?:[1-9][0-9]{0,3}|dwóch|trzech|czterech|pięciu|sześciu|siedmiu|ośmiu|"
    r"dziewięciu|dziesięciu|jedenastu|dwunastu|trzynastu|czternastu|piętnastu|"
    r"szesnastu|siedemnastu|osiemnastu|dziewiętnastu|dwudziestu)"
)
_ORDER_MATERIALS = {
    "ceramiczne": "z ceramiki",
    "drewniane": "z drewna",
    "kartonowe": "z kartonu",
    "metalowe": "z metalu",
    "papierowe": "z papieru",
    "plastikowe": "z plastiku",
    "szklane": "ze szkła",
    "stalowe": "ze stali",
}
_ORDER_MATERIAL_STEMS = "|".join(material[:-1] for material in _ORDER_MATERIALS)
_ORDER_SPEC = (
    rf"(?:zlecono|polecono) (?P<task>przygotowanie|wykonanie) "
    rf"(?P<count>{_ORDER_COUNT}) (?:{_ORDER_MATERIAL_STEMS})ych (?P<item>{_NAME})"
)
_ORDER_START_UNCONFIRMED = (
    r"(?:rozpoczęcie(?: prac)? (?:jest|pozostaje) niepotwierdzone|"
    r"nie potwierdzono rozpoczęcia(?: prac)?|brak potwierdzenia rozpoczęcia(?: prac)?)"
)
_ORDER_MATERIAL_EDIT = re.compile(
    rf"(?P<item>{_NAME}) mają być (?P<material>{'|'.join(_ORDER_MATERIALS)}),? "
    r"(?:liczba|ilość) (?:pozostaje )?bez zmian",
    re.I,
)
_ORDER_STATUS_QUERY = re.compile(
    r"jaki jest (?:aktualny )?stan(?: zlecenia)?|"
    r"(?:podaj|zapisz) (?:aktualny )?stan(?: zlecenia)? w jednym zdaniu",
    re.I,
)


def _matches_order_item(original: str, updated: str) -> bool:
    item = updated.casefold()
    forms = {item}
    if item.endswith(("a", "e", "i", "y")):
        stem = item[:-1]
        forms.update((stem, stem + "ów", stem + "i", stem + "y"))
    return original.casefold() in forms


def _ordered_material_status(current: _Turn, previous: _Turn) -> str | None:
    if not _ORDER_STATUS_QUERY.fullmatch(current.request):
        return None
    roles = {"order": _ORDER_SPEC, "unknown": _ORDER_START_UNCONFIRMED}
    if initial := current.bind(**roles):
        if "w jednym zdaniu" in current.request.casefold():
            return f"{initial['order'][0][0].upper()}{initial['order'][0][1:]}, ale nie potwierdzono rozpoczęcia prac."
        return f"{_sentence(initial['order'][0])} Brak potwierdzenia rozpoczęcia prac."
    facts = previous.bind(**roles)
    revision = _ORDER_MATERIAL_EDIT.fullmatch(" ".join(current.clauses))
    if facts is None or revision is None:
        return None
    order = facts["order"]
    if not _matches_order_item(order["item"], revision["item"]):
        return None
    material = _ORDER_MATERIALS[revision["material"].casefold()]
    return (
        f"Zlecono {order['task']} {order['count']} {order['item']} {material}, "
        "ale nie potwierdzono rozpoczęcia prac."
    )


def _delivery_history_clauses(text: str) -> tuple[str, ...]:
    if not text or len(text) > 650:
        return ()
    parsed = _Turn.parse(text)
    if parsed.clauses:
        return parsed.clauses
    return tuple(part for part in _END.split(text) if part)


def clause_evidence_status(text: str, earlier: Sequence[str]) -> str | None:
    """Answer complete evidence slices, binding follow-ups only to prior user facts."""
    current = _Turn.parse(text)
    if not current.clauses:
        return None
    previous = _Turn.parse(earlier[-1]) if earlier else _Turn((), "")
    if delivery := delivery_evidence_status(
        current.clauses,
        current.request,
        _delivery_history_clauses(earlier[-1]) if earlier else (),
        _Turn.parse(earlier[-2]).clauses if len(earlier) >= 2 else (),
    ):
        return delivery
    if marking := _marking_status(current, previous, earlier):
        return marking
    for interpret in (
        _task_report,
        _dispatch,
        _acceptance,
        _version_decision,
        _catalog_publication,
        _field_status,
        _batch_status,
        _opening_status,
        _callback_status,
        _shift_status,
        _correction_status,
        _planned_access,
        _signature_copy,
        _readiness_status,
        _readiness_for_pickup,
        _released_component,
        _retained_collection,
        _posted_schedule,
        _attendance_status,
        _conditional_approval,
        _plan_after_condition,
        _scoped_agreement,
        _separate_account_and_record,
        _corrected_counted_account,
        _conditional_grant_status,
        _ordered_material_status,
    ):
        if answer := interpret(current, previous):
            return answer
    return None
