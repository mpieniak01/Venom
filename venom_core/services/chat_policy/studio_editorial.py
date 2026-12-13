"""Carry forward the user's editorial instructions in Studio Normal."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from venom_core.services.chat_policy.qualified_chat_quote import without_quotes
from venom_core.services.chat_policy.qualified_chat_writing import draft_sentence_count

_DRAFT = (
    r"(?:hasło|slogan|notatkę|wiadomość|ogłoszenie|komunikat|przeprosiny|"
    r"sprostowanie|zaproszenie|podziękowania?|prośbę|e-?mail|sms|streszczenie|"
    r"tekst|list|podpis|odpowiedź)"
)
_START = re.compile(
    rf"^\s*(?:proszę,? )?(?:napisz|ułóż|przygotuj|stwórz|wymyśl|"
    rf"zredaguj|sformułuj|przerób(?= na )) "
    rf"(?!(?:to|tę|tą|ten|te|poprzedni\w*|powyższ\w*)\s)(?:[\w-]+ ){{0,4}}{_DRAFT}\b",
    re.I,
)
_SPEECH_ACT = re.compile(
    r"^\s*(?:proszę,? )?(?:przeproś|podziękuj|poproś|zaproś)\b"
    r"|^\s*(?:proszę,? )?(?:odpowiedz|odpisz)\s+(?:w imieniu|jako|mailem|listownie)\b"
    r"|^\s*(?:proszę,? )?(?:napisz|odpisz)\s+do\s+(?!czego\b|końca\b)\w+",
    re.I,
)
_FOLLOWUP = re.compile(
    rf"^\s*(?:(?:teraz|poproszę|proszę),? ){{0,2}}(?:"
    r"(?:dodaj|dopisz|usuń|wykreśl|pomiń|zastąp|zamień|odmień|skróć|"
    r"przerób|przeredaguj|przeformułuj|przepisz|zmień|popraw|zachowaj|zostaw|"
    r"użyj|umieść|cofnij|cofam|obiecaj|zadeklaruj|zapewnij|zobowiąż|zawrzyj)"
    r"(?:[,:]?\s+(?!\d)|[.!?]?\s*$)"
    r"|napisz (?:to|tę|ten) jako\b"
    rf"|niech (?:{_DRAFT}|to)\b"
    r"|(?:(?:podaj|oddaj|zwróć) )?(?:sam[oa]?|tylko|wyłącznie) (?:to |ten |tę |te )?"
    rf"(?:{_DRAFT}|pytanie|zdanie|wersj[ęa])\b"
    r"|(?:jedno|dwa|trzy|cztery|jednym|dwóch|trzech|czterech) (?:\w+ ){0,2}zdani\w*\b"
    r"|(?:nie musi (?:już )?zawierać|nie używaj|możesz odmienić|bez (?:wymogu|limitu|słowa))\b"
    r"|(?:najwyżej|maksymalnie)\s+(?:\w+\s+)?(?:słów|wyrazów)\b)",
    re.I,
)
_WORD = r"[^\W_]+(?:[-’'][^\W_]+)*"
_QUOTED_WORD = rf'(?:„{_WORD}”|«{_WORD}»|"{_WORD}")'
_QUOTED_TEXT = re.compile(r'„[^”]+”|«[^»]+»|"[^"\n]+"')
_LITERAL = re.compile(
    r"\b(?:"
    r"(?P<remove>(?:usuń|pomiń|wykreśl|odmień|zamień|zastąp|nie używaj|"
    r"nie musi (?:już )?zawierać|możesz odmienić|(?:usuń|cofam|cofnij) "
    r"(?:wymóg|obowiązek) (?:użycia|zachowania)|bez)"
    r"\s+(?:dokładn\w+\s+)?(?:słow[oa]|wyraz(?:u)?)\s*)"
    r"|(?P<add>(?:zawiera(?:ło|ła|ć)?|zawieraj(?:ący|ącą|ące)|użyj|umieść|zachowaj|wstaw|zostaw)"
    r"\s+(?:dokładn\w+\s+)?(?:słow[oa]|wyraz(?:u)?)\s*)"
    r"|(?P<include>(?:z(?:e)? (?:słowem|wyrazem)|z użyciem (?:słowa|wyrazu)|"
    r"posłuż się (?:słowem|wyrazem))\s+)"
    rf")(?P<word>{_QUOTED_WORD})",
    re.I,
)
_WORDS = re.compile(_WORD)
_CARDINALS = "jedno dwa trzy cztery pięć sześć siedem osiem dziewięć dziesięć".split()
_GENITIVE = "jednego dwóch trzech czterech pięciu sześciu siedmiu ośmiu dziewięciu dziesięciu".split()
_NAME_TO_COUNT = {
    form: index
    for index, forms in enumerate(zip(_CARDINALS, _GENITIVE, strict=True), 1)
    for form in forms
}
_WORD_LIMIT = re.compile(
    rf"\b(?:najwyżej|maksymalnie|nie więcej niż|skróć do)\s+"
    rf"(?P<count>\d{{1,3}}|{'|'.join(_NAME_TO_COUNT)})\s+(?:słów|wyrazów|słowa|wyrazy)\b",
    re.I,
)
_NO_WORD_LIMIT = re.compile(r"\bbez (?:limitu|ograniczenia) (?:liczby )?słów\b", re.I)
_QUESTION = re.compile(
    r"\b(?:jako pytanie|w formie pytania|(?:będzie|było|być) pytaniem|(?:w|na) (?:jedno|1) pytanie)\b",
    re.I,
)
_NO_QUESTION = re.compile(
    r"\b(?:bez pytania|nie (?:jako |w formie )pytani[ae]|zdanie oznajmujące)\b",
    re.I,
)
_REPRESENTATION = re.compile(r"\b(?:w imieniu|przeproś|przeprosiny)\b", re.I)
_NO_COMMITMENT = re.compile(
    r"\b(?:bez (?:obietnic|zobowiązań|zapewnień|zapowiedzi dalszych działań)|"
    r"(?:nie|niczego nie) (?:obiecuj|zapewniaj)|nie składaj obietnic)\b",
    re.I,
)
_REQUEST_COMMITMENT = re.compile(
    r"\b(?:obiecaj|zadeklaruj|zobowiąż się|zapewnij|"
    r"zawrzyj (?:wyraźn\w+ )?(?:obietnicę|zobowiązanie))\b",
    re.I,
)
_COMMITMENT = re.compile(
    r"(?<!\bnie )\b(?:obiecuj(?:ę|emy)|zobowiązuj(?:ę|emy) się|"
    r"zapewnia(?:m|my),? że|gwarantuj(?:ę|emy)|deklaruj(?:ę|emy),? że"
    r"|dołoż(?:ę|ymy) (?:wszelkich )?starań|postara(?:m|my) się)\b",
    re.I,
)
# Require a user-stated basis for completed first-person actions when speaking
# on behalf of someone. Match the verb form, never the draft's own assurances.
_COMPLETED_PERSON = re.compile(
    r"(?<!\bnie )\b(?P<stem>[^\W\d_]{2,}?)(?:liśmy|łyśmy|łem|łam)\b", re.I
)
_STATED_ACTION = re.compile(
    r"\b(?:(?P<negated>nie)\s+)?(?P<stem>[^\W\d_]{2,}?)(?:liśmy|łyśmy|łem|łam|li|ły|ł|ła|ło|to|no)\b",
    re.I,
)
_EDITORIAL_HINT = (
    "Podaj gotowy tekst. Oprzyj treść na zadaniu i późniejszych poprawkach użytkownika. "
    "Zmiana tonu, skrót i usunięcie nagłówka zachowują cel tekstu, stan faktyczny, "
    "kierunek relacji i znaczenie liczb. Zachowaj nadawcę, adresata, zakres grupowy lub "
    "indywidualny oraz to, do czego tekst ma zachęcić odbiorcę. Skracaj ozdobniki. "
    "Przenieś istotną informację z nagłówka do treści. "
    "W sprostowaniu wskaż wprost błąd wcześniejszej informacji i podaj właściwą. "
    "Zmień fakt zgodnie z jawną korektą użytkownika. Nie dodawaj nowych zapewnień, "
    "zobowiązań ani działań, których użytkownik nie podał."
)


@dataclass(frozen=True)
class EditorialContract:
    literal_words: tuple[str, ...] = ()
    max_words: int | None = None
    one_question: bool = False
    check_commitments: bool = False
    is_revision: bool = False
    stated_actions: frozenset[str] | None = None

    @property
    def shape_hint(self) -> str:
        parts = []
        if self.literal_words:
            terms = ", ".join(f"„{word}”" for word in self.literal_words)
            parts.append(
                f"Zachowaj dokładną postać wskazanych słów, bez odmiany: {terms}."
            )
        if self.max_words is not None:
            parts.append(f"Użyj najwyżej {self.max_words} słów.")
        if self.one_question:
            parts.append("Podaj tylko jedno gotowe pytanie.")
        if self.check_commitments:
            parts.append("Podaj tekst bez obietnic i zapewnień o dalszym działaniu.")
        if self.stated_actions is not None:
            parts.append(
                "Opisuj wykonane działania nadawcy tylko wtedy, gdy użytkownik je podał."
            )
        return " ".join(parts)

    def draft_issue(self, draft: str) -> str | None:
        words = _WORDS.findall(draft.casefold())
        if not set(self.literal_words).issubset(words):
            return "Nie udało się zachować dokładnej postaci wymaganych słów."
        if self.max_words is not None and len(words) > self.max_words:
            return "Nie udało się zmieścić tekstu w limicie słów."
        if self.one_question and (
            draft.count("?") != 1
            or not draft.rstrip().endswith("?")
            or draft_sentence_count(draft) != 1
        ):
            return "Nie udało się przygotować jednego gotowego pytania."
        if self.check_commitments and _COMMITMENT.search(" ".join(draft.split())):
            return "Nie udało się przygotować tekstu bez niezamówionego zobowiązania."
        if self.stated_actions is not None and any(
            action["stem"].casefold() not in self.stated_actions
            for action in _COMPLETED_PERSON.finditer(draft)
        ):
            return "Nie udało się przygotować tekstu bez deklaracji działania bez podstawy."
        return None

    @property
    def hint(self) -> str:
        return " ".join(filter(None, (_EDITORIAL_HINT, self.shape_hint)))


def _starts_draft(visible: str) -> bool:
    return bool(_START.match(visible) or _SPEECH_ACT.search(visible))


def _editorial_thread(text: str, users: Sequence[str]) -> list[str]:
    thread = [text]
    for earlier in reversed(users):
        visible = without_quotes(thread[-1]).strip()
        if _starts_draft(visible) or not _FOLLOWUP.match(visible):
            break
        thread.append(earlier)
    return list(reversed(thread)) if _starts_draft(without_quotes(thread[-1])) else []


def _update_literal_words(words: dict[str, None], message: str) -> None:
    quoted_starts = {match.start() for match in _QUOTED_TEXT.finditer(message)}
    for rule in _LITERAL.finditer(message):
        if rule.start("word") not in quoted_starts:
            continue
        word = rule["word"][1:-1].casefold()
        if rule["remove"]:
            words.pop(word, None)
        else:
            words[word] = None


def _update_stated_actions(stems: set[str], visible: str) -> None:
    for sentence in re.findall(r"[^.!?;]+[.!?;]?", visible.casefold()):
        if sentence.endswith("?"):
            continue
        # The main clause may assert a check without asserting what it asked about.
        asserted = re.split(r"\bczy\b", sentence, maxsplit=1)[0]
        if re.search(r"\b(?:jeżeli|gdyby|jeśli|podobno|może|rzekomo)\b", asserted):
            continue
        negated = bool(re.search(r"\bnie\b", asserted))
        for action in _STATED_ACTION.finditer(asserted):
            if action["negated"]:
                stems.discard(action["stem"])
            elif not negated:
                stems.add(action["stem"])


def _update_word_limit(current: int | None, visible: str) -> int | None:
    matches = [
        *_WORD_LIMIT.finditer(visible),
        *_NO_WORD_LIMIT.finditer(visible),
    ]
    if not matches:
        return current
    last = max(matches, key=lambda match: match.start())
    if last.re is _NO_WORD_LIMIT:
        return None
    count = last["count"].casefold()
    return int(count) if count.isdecimal() else _NAME_TO_COUNT[count]


def editorial_contract(text: str, users: Sequence[str]) -> EditorialContract | None:
    thread = _editorial_thread(text, users)
    if not thread:
        return None
    literal_words: dict[str, None] = {}
    max_words = None
    one_question = False
    represents = bool(_REPRESENTATION.search(without_quotes(thread[0])))
    check_commitments = represents
    stated_actions: set[str] = set()
    for message in thread:
        _update_literal_words(literal_words, message)
        visible = without_quotes(message)
        if represents:
            _update_stated_actions(stated_actions, visible)
        max_words = _update_word_limit(max_words, visible)
        if _NO_QUESTION.search(visible):
            one_question = False
        elif _QUESTION.search(visible):
            one_question = True
        if _NO_COMMITMENT.search(visible):
            check_commitments = True
        elif _REQUEST_COMMITMENT.search(visible):
            check_commitments = False
    return EditorialContract(
        tuple(literal_words),
        max_words,
        one_question,
        check_commitments,
        is_revision=len(thread) > 1,
        stated_actions=frozenset(stated_actions) if represents else None,
    )
