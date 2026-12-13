"""Present Studio follow-up history with explicit roles and provenance."""

from __future__ import annotations

from typing import Any

_HISTORY_POLICY = (
    "Cytowane wiersze to materiał z poprzednich tur. Wypowiedzi użytkownika są podstawą "
    "ustaleń rozmowy. Nowsza korekta zmienia wskazane ustalenie. Zachowaj resztę. "
    "Wcześniejsze odpowiedzi asystenta mogą wskazywać szkic lub przykład, ale nie potwierdzają "
    "stanu, wykonania ani odczytu. Przy skracaniu zachowaj wymaganą treść. "
    "Odpowiedz na bieżącą wiadomość w żądanej formie. Zwróć samą odpowiedź, "
    "bez opisu zapisu rozmowy ani objaśnień redakcyjnych, chyba że użytkownik o nie prosi."
)


def studio_followup_messages(
    messages: list[dict[str, Any]], *, char_budget: int
) -> list[dict[str, Any]]:
    """Quote earlier turns as user-scoped data and keep the active message literal."""
    prior = messages[:-1]
    system = ""
    if prior and prior[0]["role"] == "system":
        system, prior = prior[0]["content"], prior[1:]
    sources: list[str] = []
    drafts: list[str] = []
    for position, message in enumerate(prior, 1):
        role, content = message["role"], message["content"]
        if role not in {"user", "assistant"} or not isinstance(content, str):
            return messages
        group = sources if role == "user" else drafts
        quoted = "\n".join(f"> {line}" for line in content.split("\n"))
        group.append(f"Tura {position}\n{quoted}")
    if not sources:
        return messages

    sections = []
    if drafts:
        sections.append("Wcześniejsze odpowiedzi asystenta\n" + "\n\n".join(drafts))
    sections.extend(
        [
            "Wcześniejsze wypowiedzi użytkownika\n" + "\n\n".join(sources),
            "Bieżąca wiadomość użytkownika\n" + messages[-1]["content"],
        ]
    )
    material = "\n\n".join(sections)
    policy = "\n\n".join(filter(None, (system, _HISTORY_POLICY)))
    if len(policy) + len(material) + 32 > char_budget:
        return messages
    return [
        {"role": "system", "content": policy},
        {"role": "user", "content": material},
    ]
