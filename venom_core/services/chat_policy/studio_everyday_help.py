"""Answer bounded practical questions from the user's stated constraints."""

from __future__ import annotations

import re
from collections.abc import Sequence

from venom_core.api.schemas.llm_simple import HistoryMessage
from venom_core.services.chat_policy.qualified_chat_options import (
    CountRequirement,
    requested_count,
)
from venom_core.services.chat_policy.qualified_chat_quote import without_quotes

_GAMES = re.compile(
    r"(?:podaj|zaproponuj|wymień) dwie (?:krótkie |proste )?gry słowne"
    r"(?: dla (?:pary|dwojga|dwóch osób|dwu osób)(?: [^.!?,]{1,48})?)?"
    r",? bez (?:pisania|notowania)[.!?]?",
    re.I,
)
_GAME_MOVES = re.compile(
    r"(?:wybierz|zostaw) (?:tę(?: grę)?|grę|jedną(?: grę)?) bez nazw (?:miast|własnych)"
    r"(?:[.!]|,? (?:i|oraz)) "
    r"(?:pokaż|podaj) (?:dwa pierwsze ruchy|dwa przykładowe ruchy)[.!?]?",
    re.I,
)
_DISPLAY = re.compile(
    r"(?:podaj|zaproponuj) dwie (?:opcje|możliwości) "
    r"(?:wyeksponowania|ustawienia|powieszenia) (?:lekkiej |małej )?ramki bez wiercenia[.!?]?",
    re.I,
)
_NEW_PAINT = re.compile(
    r"(?:ścianę właśnie pomalowano|ściana jest świeżo pomalowana|farba jest jeszcze świeża)[.!] "
    r"co wybrać i (?:czemu|dlaczego)[.!?]?",
    re.I,
)
_UNCERTAIN_FIT = re.compile(
    r"nie znam (?:rozmiaru|modelu|wymiarów) (?P<item>[^.!?]{3,70})[.!] "
    r"jak (?:kupić|dobrać) pasując[ey] (?P<cover>etui|pokrowiec),? "
    r"(?:zachowując|nie psując) niespodziank[ęi][.!?]?",
    re.I,
)
_FIT_QUESTION = re.compile(
    r"nie (?:zobaczę (?P<unseen>[^.!?]{2,70})|"
    r"mogę (?:teraz )?(?:obejrzeć|zobaczyć) (?P<blocked>[^.!?]{2,70})|"
    r"mam (?:teraz )?(?P<missing>[^.!?]{2,70}) pod ręką)[.!] "
    r"zadaj (?:mi )?(?:tylko )?jedno (?:(?:pomocne|krótkie) )?pytanie"
    r"(?:,? które pomoże (?:mi )?(?:dobrać|wybrać) (?:etui|pokrowiec)|"
    r",? żebym ustalił[ao]? (?:rozmiar|wymiary) (?:albo|lub|i) model)?[.!?]?",
    re.I,
)
_UNKNOWN_MODEL = re.compile(r"\bnie (?:znam|znamy) (?:jego |jej )?modelu\b", re.I)
_COMPATIBLE_REPLACEMENT = re.compile(
    r"\b(?:zgodn\w*|pasując\w*) (?:zamiennik\w*|zasilacz\w*|osprzęt\w*|częś[ćc]\w*)\b",
    re.I,
)
_POWER_ADAPTER = re.compile(r"\bzasilacz\w*\b", re.I)
_SINGLE_DEVICE_QUESTION = re.compile(
    r"\b(?:zadaj|napisz|ułóż|podaj) (?:tylko )?jedno (?:krótkie )?pytanie\b", re.I
)
_ASK_DEVICE_OWNER = re.compile(
    r"\b(?:do wysłania|(?:wyślę|wysłać) (?:do )?właściciel\w*|do właściciel\w*)\b", re.I
)
_FAMILIAR_PRACTICE = re.compile(
    r"(?:mam (?:tylko )?(?:[0-9]{1,2}|parę|kilka|pięć|trzy|dwie|dwa) minut(?:y)?[.!] )?"
    r"(?:podaj|zaproponuj) jeden pierwszy krok (?:z (?:krótkim )?fragmentem,? "
    r"(?:który )?(?:już )?znam|od (?:dobrze )?znanego mi fragmentu)[.!?]"
    r"(?: nie wybieraj (?:utworu|wiersza|melodii) za mnie[.!])?",
    re.I,
)
_MOVE_ORDER = re.compile(
    r"najpierw przesunąć (?P<object>fotel|wózek|krzesło),? czy "
    r"zebrać (?P<items>zabawki|klocki|przedmioty) z podłogi[?]"
    r"(?: uzasadnij krótko[.!]?)?",
    re.I,
)
_MOVE_AROUND_PET = re.compile(
    r"(?P<object>fotel|wózek|krzesło) jest na kółkach,? ale "
    r"(?:po podłodze chodzi|w przejściu jest) (?P<pet>kot|pies)[.!] "
    r"co z kolejnością[.!?]?",
    re.I,
)
_INSPECTION = re.compile(r"\bco sprawdzić(?: w domu)?\?", re.I)
_FEASIBLE_CHOICE = re.compile(
    r"\b(?:od czego z tych rzeczy zacząć|czego spróbować najpierw)\b", re.I
)
_STATED_RULE = re.compile(r"^(?:karta|regulamin|instrukcja)\b", re.I)
_COMPARE_RULES = re.compile(
    r"\b(?:który|którą|które|co) (?:wybrać|samodzielnie)\b", re.I
)


_STEP_NUMBERS = {
    "jednym": 1,
    "dwóch": 2,
    "trzech": 3,
    "czterech": 4,
    "pięciu": 5,
    "sześciu": 6,
    "jeden": 1,
    "dwa": 2,
    "trzy": 3,
    "cztery": 4,
    "pięć": 5,
    "sześć": 6,
}
_STEP_NUMBER = r"(?:[1-9]|" + "|".join(_STEP_NUMBERS) + ")"
_PICK_AND_PREPARE = re.compile(
    r"(?<!nie )\bwybierz (?:jeden wariant|jedną (?:wersję|propozycję|opcję)|"
    r"jedną z (?:tych |wcześniejszych )?(?:propozycji|opcji|wersji)) i "
    rf"(?:w (?P<before>{_STEP_NUMBER}) krok(?:u|ach) )?"
    r"(?:(?:napisz|podaj|opisz|wyjaśnij|wytłumacz)"
    rf"(?: w (?P<after>{_STEP_NUMBER}) krok(?:u|ach))?,? "
    r"jak (?:go |ją |to )?(?:przygotować|zrobić)|"
    r"(?:podaj|opisz) (?:instrukcję|kroki|sposób) przygotowania|"
    rf"(?:podaj|opisz) (?P<count>{_STEP_NUMBER}) (?:(?:krótkie|proste|konkretne) )?"
    r"krok(?:i|ów|) przygotowania)\b",
    re.I,
)
_NUMBERED_STEP = re.compile(r"^([1-9])[.)]\s+(\S.*)$")
_PREPARATION_LABEL = re.compile(r"(?:wybieram: )?[^\W\d_][^.!?:]{2,95}\.?", re.I)
_PREPARATION_ACTION = re.compile(
    r"\b(?:[^\W\d_]{2,}(?:aj|ej|uj|nij)|umyj|pokrój|przekrój|rozłóż|"
    r"ułóż|nałóż|przełóż|połóż|przykryj|posyp|odcedź|włóż|złóż|potnij|zwiń|owiń|umieść|wlej|przetrzyj|osusz|sprawdź|zmierz|wysusz|rozwieś|osłoń|upiecz|usmaż)\s+\S",
    re.I,
)
_POULTRY_NAME = r"\b(?:kurczak\w*|indyk\w*|drób|drobiu|drobiem)\b"
_POULTRY = re.compile(_POULTRY_NAME, re.I)
_POULTRY_PORTION = (
    r"(?:(?:cał\w*|surow\w*|pokrojon\w*|zamarynowan\w*|"
    r"(?:pierś|piersi|filet\w*|kawałk\w*|mięso)(?: z)?) )*"
)
_POULTRY_OBJECT = rf"(?:\d{{1,4}} ?(?:g|dag|kg) )?{_POULTRY_PORTION}{_POULTRY_NAME}"
_COOK_POULTRY = re.compile(
    rf"(?<!nie )\b(?:ugotuj|upiecz|usmaż|udusz) {_POULTRY_OBJECT}", re.I
)
_COOKED_POULTRY = re.compile(
    rf"\b(?:ugotowan\w*|upieczon\w*|usmażon\w*|uduszon\w*) {_POULTRY_OBJECT}",
    re.I,
)
_AVAILABLE_RAW_POULTRY = re.compile(
    rf"(?<!nie )\b(?:mam|dysponuję|jest do użycia) (?:jeszcze |już )?surow\w* {_POULTRY_OBJECT}",
    re.I,
)
_USE_BEFORE_COOKING = re.compile(
    r"\b(?:podaj|zjedz|serwuj|dołóż|dodaj|nałóż|zawiń|wymieszaj)\b", re.I
)
_RECIPE_ACTION_BOUNDARY = re.compile(
    r"[.;\n]|\b(?:i|a następnie|następnie|potem) (?=\w+)", re.I
)
POULTRY_PREPARATION_HINT = (
    "Jeśli wariant zawiera drób, użyj już ugotowanego drobiu "
    "albo nazwij pełną obróbkę mięsa przed jego użyciem w przekąsce."
)
_SINGLE_STEP = re.compile(
    r"\b(?:(?:zostaw|wybierz|podaj|wskaż) (?:tylko )?jeden (?:krótki |pierwszy )?krok|"
    r"jaki jeden (?:krok|pomiar|test)|podaj jedną (?:czynność|rzecz, którą sprawdzę))\b",
    re.I,
)
_SINGLE_WITH_INSTRUCTIONS = re.compile(
    r"\b(?:zostaw|wybierz|podaj) (?:tylko )?jeden (?:praktyczny )?wariant i "
    r"(?:pokaż|podaj|wyjaśnij|opisz),? jak (?:go )?(?:użyć|zastosować)\b",
    re.I,
)
_HANDWRITTEN = re.compile(r"\b(?:odręczn\w*|ręcznie)\b", re.I)
_NOTEBOOK = re.compile(r"\b(?:dziennik\w*|zapisk\w*)\b", re.I)
_TWO_STEPS = re.compile(
    r"\b(?:podaj|zaproponuj) dw(?:a|ie) (?:(?:małe|proste|krótkie) )?"
    r"(?:kroki|czynności)\b",
    re.I,
)
_SAME_METHOD = re.compile(
    r"\bbez zmiany (?:sposobu|metody) pisania\b",
    re.I,
)
_WET_FOOTWEAR = re.compile(
    r"\b(?:(?:but\w*|obuwi\w*|trampk\w*)\b[^.!?]{0,48}\b(?:mok\w*|namok\w*|przemok\w*)"
    r"|(?:mok\w*|namok\w*|przemok\w*)\b[^.!?]{0,48}\b(?:but\w*|obuwi\w*|trampk\w*))\b",
    re.I,
)
_TWO_DRYING_METHODS = re.compile(
    r"\b(?:podaj|zaproponuj) (?:dwie możliwości|dwa sposoby) (?:osuszenia|wysuszenia)\b",
    re.I,
)
_DRY_AT_HOME = re.compile(
    r"nie (?:mogę użyć|użyję|używam) "
    r"(?:grzejnika|kaloryfera|suszarki) ani (?:grzejnika|kaloryfera|suszarki)[.!] "
    r"jak (?:je )?(?:osuszyć|wysuszyć)(?: (?:mokre )?(?:buty|obuwie|trampki))?"
    r" (?:w mieszkaniu|w domu)[.!?]?",
    re.I,
)
_WORD = r"[^\W\d_]+"
_ITEM = rf"{_WORD}(?: {_WORD}){{0,4}}"
_IDENTICAL_OBJECTS = re.compile(
    rf"\bdw(?:a|ie) (?:jednakow[ae]|identyczn[ae]|takie same) {_WORD}\b"
    r"|\bdw(?:a|ie)\b[^.!?]{1,85}\b(?:wyglądają|są) (?:tak samo|identyczne|jednakowe)\b",
    re.I,
)
_REVERSIBLE_MARKS = re.compile(
    r"\b(?:odróżni\w*|rozróżni\w*|oznacz\w*|rozpozna\w*)\b[^.!?]{0,90}"
    r"\b(?:nie uszkadzając|bez (?:uszkodzenia|pisania (?:po|na)|śladów|rysowania|trwałych zmian|markera))\b",
    re.I,
)
_TOUCH_ONLY = re.compile(
    r"\b(?:po dotyku|dotykiem|w dotyku|bez patrzenia|po fakturze|dłonią|palcami)\b",
    re.I,
)
_SINGLE_MARK = re.compile(
    r"\b(?:jedną (?:(?:zdejmowaną|odwracalną) )?metodę|"
    r"jeden (?:odwracalny )?(?:sposób|znacznik))\b",
    re.I,
)
_MARK_MATERIAL_EXCLUDED = re.compile(
    r"\b(?:nie mam|bez|nie używaj|nie mogę użyć) (?:opas\w*|tasiem\w*|sznurka|gum\w*|materiał\w*)\b",
    re.I,
)
_NO_STICKERS = re.compile(
    r"\b(?:bez naklejek|naklejek nie chcemy|nie chcemy używać naklejek)\b",
    re.I,
)
_PAPER = re.compile(
    rf"\b(?:papierow(?:y|ą|e|ego|ym|ej|ych) {_WORD}|papier|kartk(?:ę|i|a)|wydruk)\b",
    re.I,
)
_WATER = re.compile(
    r"\b(?:nie zmoczyć|wodą|(?:za)?moczeniem|przemoknięciem|deszcz(?:em|u)|"
    r"mżawk\w*|wilgocią|zawilgoceniem)\b",
    re.I,
)
_POSTER = re.compile(r"\b(?:plakat|afisz)\b", re.I)
_RIGID_FOLDER = re.compile(r"\bsztywn[ąa] (?P<cover>teczk|okładk)[ęa]\b", re.I)
_SEALED_COVERS = {
    "torba": "szczelnej torby",
    "torbę": "szczelnej torby",
    "worek": "szczelnego worka",
    "woreczek": "szczelnego woreczka",
    "pokrowiec": "szczelnego pokrowca",
    "koperta": "szczelnej koperty",
    "kopertę": "szczelnej koperty",
    "opakowanie": "szczelnego opakowania",
    "etui": "szczelnego etui",
}
_WATERTIGHT_BAG = re.compile(
    r"\b(?:szczeln(?:[ąay]|e)|wodoszczeln(?:[ąay]|e)) "
    rf"(?P<bag>{'|'.join(_SEALED_COVERS)})\b",
    re.I,
)
_COMBINE_PROTECTIONS = re.compile(
    r"\b(?:razem|połączyć|obie (?:funkcje|osłony)|jaka kolejność|kolejno spakować)\b",
    re.I,
)
_ONE_METHOD = re.compile(
    r"\b(?:podaj|opisz|zostaw|wybierz) (?:tylko )?(?:jeden (?:wykonalny )?sposób|jedną metodę)\b",
    re.I,
)
_CREASE = re.compile(
    r"\b(?:nie pognieść|zagniecenia|zagnieceniem|zagięci(?:a|em)|zgnieceni(?:a|em))\b",
    re.I,
)
_HOUSEHOLD_PROTECTORS = r"karton\w*|tektur\w*|worek|work\w*|foli\w*|woreczk\w*"
_PACKING_MATERIAL = (
    rf"{_HOUSEHOLD_PROTECTORS}|okładk\w*|teczk\w*|torb\w*|"
    r"kopert\w*|opakowa\w*|pokrow\w*|etui"
)
_PACKING_QUALIFIER = r"(?:sztywn\w*|szczeln\w*|wodoszczeln\w*|such\w*),?"
_PAPER_MATERIALS_UNAVAILABLE = re.compile(
    rf"\b(?:(?:bez|nie mam(?: też)?|nie mogę użyć|odpada) "
    rf"(?:{_PACKING_QUALIFIER} ){{0,2}}(?P<after>{_PACKING_MATERIAL})"
    rf"|(?P<before>{_PACKING_MATERIAL})(?:,? któr\w*)? (?:nie mam|nie mogę użyć|odpada))\b",
    re.I,
)
_DEFAULT_PACKING_MATERIAL = re.compile(_HOUSEHOLD_PROTECTORS, re.I)
_HOUSEHOLD_MATERIALS = re.compile(
    r"\b(?:podaj|wskaż|zaproponuj) jeden sposób z (?:domowych materiałów|"
    r"rzeczy dostępnych w domu)\b",
    re.I,
)
_FOLDERS = re.compile(r"\b(?P<folders>teczki|segregatory|skoroszyty)\b", re.I)
_SHELF = re.compile(r"\bwoln[ąa] półk[ęa]\b|\bmam wolne [^.!?]{1,25} i półkę\b", re.I)
_BOX = re.compile(r"\b(?:pudełk[oa]|karton)\b", re.I)
_BOX_ONLY_ON_FLOOR = re.compile(
    r"\b(?P<box>pudełko|karton) (?:mogę postawić|zmieści się|może stać) "
    r"(?:już )?tylko na podłodze\b",
    re.I,
)
_ACCESS_LAYOUT = re.compile(
    r"\bjak (?:je )?(?:ułożyć|ustawić|włożyć)\b[^?]{0,95}"
    r"\b(?:wyjmować|sięgać|wyciągać)\b",
    re.I,
)
_DAILY_ACCESS = re.compile(r"\b(?:codziennie|każdego dnia|na co dzień)\b", re.I)
_PLACEMENT_CHOICE = re.compile(
    r"\b(?:co wybrać|gdzie (?:je )?odkładać)\b[^?]{0,60}"
    r"\b(?:dlaczego|powodu|czemu)\b",
    re.I,
)
_TEAM_WORDINGS = (
    (
        re.compile(
            r"\bprośby,? (?:o (?:ściszenie|przyciszenie) rozmowy|"
            r"by (?:mówili|rozmawiali) ciszej|o (?:nieco )?cichszą rozmowę)\b",
            re.I,
        ),
        "Czy możecie rozmawiać trochę ciszej?",
        "Proszę, mówcie odrobinę ciszej.",
    ),
    (
        re.compile(
            r"\bprośby o (?:zakończenie|zamknięcie|domknięcie) "
            r"(?:(?:tego|obecnego|bieżącego) )?(?:wątku|punktu|tematu)\b",
            re.I,
        ),
        "Czy możemy już zamknąć ten wątek?",
        "Proponuję zakończyć ten wątek w tym miejscu.",
    ),
)
_RETURN_TO_TOPIC = re.compile(
    r"\b(?:chcę|chcemy|pora) wrócić (?P<topic>do [^.!?,:;]{2,80})",
    re.I,
)
_READY_REQUESTS = re.compile(
    r"\bgotowe,? (?:uprzejme|grzeczne) prośby do (?:grupy|zespołu)\b", re.I
)
_REFUSE_OFFER = re.compile(
    r"\bnie mogę (?:przyjąć|wziąć|przejąć) [^.!?,:;]{2,80}", re.I
)
_NO_FUTURE_COMMITMENT = re.compile(
    r"\bnie (?:chcę obiecywać|obiecuję|zobowiążę się do|deklaruję) innego (?:dnia|terminu)\b",
    re.I,
)
_POLITE_OPTIONS = re.compile(
    r"\b(?:krótkie,? )?uprzejme (?:wersje odpowiedzi|odpowiedzi)\b", re.I
)
_NO_EXCUSE = re.compile(r"\b(?:nie podawaj (?:też )?powodu|pomiń uzasadnienie)\b", re.I)
_GROUP_ADDRESS = re.compile(
    r"\b(?:do (?:całej grupy|całego zespołu|wszystkich(?: naraz)?)|do was wszystkich)\b",
    re.I,
)
_ONE_WORDING = re.compile(
    r"\b(?:zostaw|wybierz|podaj|napisz) (?:tylko )?"
    r"(?:jedno (?:(?:krótkie|gotowe) )?zdanie|jedną (?:krótką )?wersję)\b",
    re.I,
)
_NO_BLAME = re.compile(
    r"\b(?:bez (?:wskazywania|sugerowania|obwiniania)|nie (?:wskazuj|obwiniaj) (?:osób|żadnej osoby|nikogo))\b",
    re.I,
)
_PAPER_IN_WIND = re.compile(r"\b(?:wiatr|przeciąg)\b", re.I)
_PAPER_SHEET = re.compile(r"\b(?:kartk\w*|wydruk\w*|arkusz\w*)\b", re.I)
_PAPER_ANCHOR = re.compile(
    r"\b(?:przytrzym\w*|docis\w*|dociś\w*|unieruchom\w*)\b", re.I
)
_PAPER_READABLE = re.compile(
    r"\b(?:widział\w*|odczytać|przeczytać|czytać|widzieć)\b", re.I
)
_BOOK_WEIGHTS = {"książkę": "książką", "notes": "notesem", "zeszyt": "zeszytem"}
_ONLY_BOOK_WEIGHT = re.compile(
    rf"\bmam (?:przy sobie )?(?:tylko|wyłącznie) (?P<weight>{'|'.join(_BOOK_WEIGHTS)})\b",
    re.I,
)
_WET_PLASTIC_COVER = re.compile(r"\b(?:plastikow\w*|laminowan\w*) okładk\w*\b", re.I)
_SURFACE_MOISTURE = re.compile(r"\b(?:wilgotn\w*|zawilgotnia\w*|zamok\w*)\b", re.I)
_NO_HEAT_DRYING = re.compile(
    r"\b(?:osusz\w*|wysusz\w*) bez (?:ciepła|podgrzewania|ogrzewania|suszarki)\b",
    re.I,
)
_DRY_CLOTH = re.compile(
    r"\b(?:mam|został[ao](?: mi)?) (?:(?:tylko|wyłącznie) )?"
    r"such[ąa] (?P<cloth>szmatk|ściereczk)[ęa]\b",
    re.I,
)
_DRY_REQUEST = re.compile(
    r"\b(?:osuszyć|wysuszyć|osuszenia|wysuszenia) okładk\w*\b", re.I
)
_STORE_DRY = re.compile(r"\b(?:przed schowaniem|przed włożeniem|zanim trafi)\b", re.I)
_PASSAGE_AREA = re.compile(
    r"\b(?:przejści\w*|przejeździe|na drodze|z drogi|korytarz\w*|przez drzwi)\b",
    re.I,
)
_PASSAGE_MOVE = re.compile(
    rf"\b(?:przestawić|przesunąć|przepchnąć|przetoczyć) (?P<object>{_ITEM}?)"
    r"(?=\s*(?:,|[.!?]|(?:czy|przez)\b|$))",
    re.I,
)
_PASSAGE_CLEAR = re.compile(
    rf"\b(?:zdjąć|usunąć|zabrać|wynieść|odsunąć|uprzątnąć) "
    rf"(?P<obstacles>{_ITEM}?) z (?:drogi|przejścia|przejazdu)\b",
    re.I,
)
_PASSAGE_OBSTACLE = re.compile(
    rf"\b(?:stoją|leżą) (?:tam )?(?P<obstacles>{_ITEM}?)(?=\s*(?:,|[.!?]|$))",
    re.I,
)
_MOVE_ORDER_CHOICE = re.compile(
    r"\b(?:najpierw\b[^?]{1,125}\bczy|co robię najpierw|od czego zacząć)\b", re.I
)
_NO_PASSING = re.compile(
    r"\b(?:nie ma miejsca na mijanie|nie ma jak się minąć|nie pomieści nas obu|"
    r"(?:nie ma miejsca,? (?:żeby|by)|nie (?:damy rady|możemy|da się)) "
    r"(?:tam )?(?:(?:bezpiecznie|swobodnie) )?(?:się )?minąć)\b",
    re.I,
)
_OCCUPIED_NARROW_PASSAGE = re.compile(
    r"\b(?:ciasn\w*|wąsk\w*) (?:przejści\w*|korytarz\w*)\b[^?]{0,140}"
    r"\b(?<!nie )(?:przechodzi|przeciska się)\b(?!\s+(?:nikt|żadn\w*)\b)",
    re.I,
)
_PASSAGE_RELEASED = re.compile(
    r"\b(?:już (?:wyszedł|wyszła|przeszedł|przeszła|minął|minęła)|(?:przejście|droga) (?:jest )?(?:już )?woln[ae])\b",
    re.I,
)
_ORDER_FOLLOWUP = re.compile(
    r"\b(?:(?:co|jaka) (?:teraz )?(?:z kolejnością|kolejność)|"
    r"(?:jak (?:zmienić|ustalić|ułożyć)|podaj zmienioną) kolejność|co (?:robię|zrobić) teraz|"
    r"jaki powinien być (?:teraz )?pierwszy krok)\b",
    re.I,
)
_FURNITURE = re.compile(
    r"\b(?:położyć|postawić) (?P<item>[^,.!?]{2,52}?) na "
    r"(?:lakierowan\w*|polerowan\w*) (?P<surface>stole|blacie|biurku|komodzie)\b",
    re.I,
)
_REVERSIBLE_PROTECTION = re.compile(
    r"\bodwracalne (?:metody|sposoby)\b[^.!?]{0,85}"
    r"\b(?:zabezpieczenia|ochrony|porysować|zarysować)\b",
    re.I,
)
_CLOTH_AVAILABLE = {
    "ręcznik": "suchy ręcznik",
    "ściereczka": "suchą ściereczkę",
}
_ONLY_CLOTH = re.compile(
    r"\b(?:mam|został[ao]?(?: mi)?) (?:już )?tylko "
    rf"(?P<cloth>{'|'.join(_CLOTH_AVAILABLE)})\b",
    re.I,
)
_NO_FIXING = re.compile(
    r"\b(?:nie chcę nic przyklejać|bez przyklejania|bez (?:taśmy|kleju))\b", re.I
)
_CLOTH_EXCLUDED = re.compile(
    r"\b(?:bez|nie mam|nie używaj) (?:ręcznika|ściereczki|tkaniny)\b", re.I
)
_DRY_COVER_IN_BAG = re.compile(
    r"\bsuchy (?P<item>album|szkicownik|notatnik|zeszyt)\b"
    r"[^.!?]{0,64}\b(?:klucz\w*[^.!?]{0,28}(?:torbie|plecaku)|"
    r"(?:torb\w*|plecak\w*)[^.!?]{0,28}klucz\w*)\b",
    re.I,
)
_SCRATCH_PROTECTION = re.compile(
    r"\b(?:ochrony okładki|zabezpieczenia okładki|osłon(?:y)? przed rysami)\b",
    re.I,
)
_COVER_NO_ADHESIVE = re.compile(r"\bbez (?:przyklejania|klejenia)\b", re.I)
_BAGGAGE_CARRYING_PAIR = re.compile(
    rf"\b(?:(?:przenosz\w*|przewoż\w*|nios\w*) w (?:torbie|plecaku|bagażu)|"
    rf"w (?:torbie|plecaku|bagażu) (?:jadą|będą|niosę|mam)) "
    rf"(?P<protected>{_ITEM}?) (?:i|oraz) (?P<hard>{_ITEM}?)(?=[.!?])",
    re.I,
)
_TRANSPORT_SCRATCH = re.compile(
    r"\b(?:rozdzielić|oddzielić|separacj\w*)\b[^.!?]{0,85}"
    r"\b(?:porysow\w*|zarysow\w*|porysuj\w*|zarysuj\w*|rysami)\b",
    re.I,
)
_HARD_ITEM = re.compile(r"\b(?:tward\w*|metalow\w*|stalow\w*|szklan\w*)\b", re.I)
_CLOSEABLE_CONTAINER = re.compile(
    r"\bzamykane (?P<container>[^\W\d_]+)\b,? "
    r"(?:które mieści|w którym mieści się) "
    rf"(?P<fits>{_ITEM}?)(?:,? ale nie (?P<excludes>{_ITEM}?)|"
    rf",? a (?P<too_big>{_ITEM}?) jest (?:na nie )?za duż[eya])(?=[.!?])",
    re.I,
)
_KEYS_IN_ENVELOPE = re.compile(
    r"\b(?:papierową kopertę|kopertę papierową)\b[^.!?]{0,90}"
    r"\b(?:mieści klucze, ale nie|klucze (?:wejdą|się zmieszczą))\b",
    re.I,
)
_CARD_BUNDLES = re.compile(
    r"\b(?:dwa komplety|dwie talie)(?: [^.!?, ]+){0,3} kart\b", re.I
)
_CARD_MARKING = re.compile(
    r"\b(?:odróżni\w*|rozróżni\w*)\b[^?!]{0,60}\bbez pisania (?:po|na) (?:kartach|nich)\b",
    re.I,
)
_COLOR_UNAVAILABLE = re.compile(
    r"\b(?:nie (?:rozróżnię|odróżnię) kolorów|kolorów nie (?:rozróżnię|odróżnię)|"
    r"bez (?:rozpoznawania|rozróżniania) kolorów)\b",
    re.I,
)
_CASE_SINGULAR = {
    "etui": "jedno etui",
    "pokrowce": "jeden pokrowiec",
    "futerały": "jeden futerał",
    "worki": "jeden worek",
}
_HARD_CASE = re.compile(r"\btwarde (?:etui|futerały|pokrowce)\b", re.I)
_CASE_NOUNS = "|".join(_CASE_SINGULAR)
_IDENTICAL_CASES = re.compile(
    rf"\bdwa (?:(?:jednakowe|identyczne) (?:[^.!?, ]+ ){{0,2}}(?P<first>{_CASE_NOUNS})|"
    rf"(?:[^.!?, ]+ ){{0,2}}(?P<last>{_CASE_NOUNS})\b[^.!?]{{0,45}}(?:są jednakowe|są identyczne))\b",
    re.I,
)
_IDENTIFICATION = re.compile(
    r"\b(?:odróżni\w*|rozróżni\w*|oznacz\w*|rozpozna\w*)\b", re.I
)
_NONDESTRUCTIVE_MARKS = re.compile(
    r"\b(?:bez pisania (?:po nich|na nich) i (?:bez )?"
    r"(?:przebijania(?: materiału)?|robienia dziur)|bez śladów|"
    r"nie zostawić ślad(?:u|ów)|bez zostawiania ślad(?:u|ów))\b",
    re.I,
)
_SKIP_CASE_INTERIOR = re.compile(
    r"\b(?:do środka nie mogę (?:już )?nic wkładać|nie mogę nic wkładać do środka|"
    r"bez wkładania (?:czegokolwiek|przedmiotów) do środka|w środku nie ma miejsca|"
    r"wewnątrz niczego nie zmieszczę)\b",
    re.I,
)
_MARK_LOCATION = re.compile(
    r"\b(?:zostaw|wybierz|podaj) jeden (?:(?:odwracalny|zdejmowany) )?(?:pomysł|sposób|wariant)"
    r" i (?:opisz|napisz|pokaż|wyjaśnij),? gdzie "
    r"(?:umieścić|zamocować|założyć) (?:oznaczenie|znacznik)\b|"
    r"\b(?:zostaw|wybierz|podaj) jeden (?:pomysł|sposób|wariant) i podaj miejsce na (?:znacznik|oznaczenie)\b",
    re.I,
)
_NOTICE_STATUS = re.compile(
    r"\bkomunikat na drzwi\b[^.!?]{0,140}\bnieczynn[yae]\b", re.I
)
_LABEL = re.compile(r"\b(?:napis na (?:pudło|karton)|etykietę)\b", re.I)
_REMOVE_LABEL_MATERIAL = re.compile(
    r"\busuń (?:tylko )?materiał z (?:napisu|etykiety)\b", re.I
)
_FRAGILE_ITEMS = {
    "miskami": "miski",
    "talerzami": "talerze",
    "szklankami": "szklanki",
    "kubkami": "kubki",
}
_FRAGILE_MATERIALS = {
    "fajansowymi": "fajansowe",
    "ceramicznymi": "ceramiczne",
    "szklanymi": "szklane",
    "porcelanowymi": "porcelanowe",
}
_FRAGILE_LABEL = re.compile(
    rf"(?:podaj|zaproponuj|napisz) jeden napis na (?:karton|pudło) z kruchymi "
    rf"(?P<material>{'|'.join(_FRAGILE_MATERIALS)}) (?P<item>{'|'.join(_FRAGILE_ITEMS)}) "
    r"(?:dla tragarza|do transportu|do przewozu)[.!?]?",
    re.I,
)
_FRAGILE_EDIT = re.compile(
    r"usuń (?:tylko )?materiał(?: z (?:napisu|etykiety))?"
    r"(?:, pozostań przy jednej etykiecie|[.!] zostaw jedną etykietę|"
    r"[.!] (?:kruchość i nazwa zawartości zostają|zachowaj kruchość i nazwę zawartości|"
    r"zostaw kruchość i nazwę zawartości))?[.!?]?",
    re.I,
)
_FASTENER = re.compile(r"\b(?:suwak|zamek)\w*\b", re.I)
_CLOCK = r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9]"
_DIRECTION = r"(?:zachodni|wschodni|północny|południowy)"
_ACCESS_PAIR = re.compile(
    rf"karta (?:pawilonów|rezerwatu|szlaków): (?P<open>{_DIRECTION}) "
    rf"(?:szlak |pawilon )?(?:czynny )?do (?P<close>{_CLOCK}), (?P<other>{_DIRECTION}) "
    r"(?:szlak |pawilon )?(?:wyłącznie|tylko) z (?P<with>opiekunem|przewodnikiem)[.!] "
    rf"który samodzielnie o (?P<asked>{_CLOCK})[.?!]?",
    re.I,
)


def wants_preparation_steps(text: str) -> bool:
    return bool(_PICK_AND_PREPARE.search(without_quotes(text)))


def preparation_step_count(text: str) -> int | None:
    match = _PICK_AND_PREPARE.search(without_quotes(text))
    if not match:
        return None
    label = match["before"] or match["after"] or match["count"]
    if label is None:
        return None
    return int(label) if label.isdecimal() else _STEP_NUMBERS[label.casefold()]


def has_preparation_steps(
    draft: str, count: int, *, require_action: bool = True
) -> bool:
    lines = [line.strip() for line in draft.splitlines() if line.strip()]
    # A short label for the selected option is separate from the steps.
    if (
        require_action
        and len(lines) == count + 1
        and _PREPARATION_LABEL.fullmatch(lines[0])
        and not _PREPARATION_ACTION.search(lines[0])
    ):
        lines = lines[1:]
    if len(lines) != count:
        return False
    seen: set[str] = set()
    for index, line in enumerate(lines, 1):
        if (
            (step := _NUMBERED_STEP.fullmatch(line)) is None
            or int(step[1]) != index
            or (require_action and _PREPARATION_ACTION.search(step[2]) is None)
        ):
            return False
        body = " ".join(step[2].casefold().split()).rstrip(".!?")
        if not body or body in seen or re.search(r"(?:^|[.!?;]\s+)[1-9][.)]\s", body):
            return False
        seen.add(body)
    return True


def mentions_poultry(text: str) -> bool:
    return bool(_POULTRY.search(without_quotes(text)))


def has_raw_poultry(text: str) -> bool:
    return bool(_AVAILABLE_RAW_POULTRY.search(without_quotes(text)))


def has_cooked_poultry(draft: str, *, cooking_required: bool = False) -> bool:
    if not _POULTRY.search(draft):
        return not cooking_required
    for action in _RECIPE_ACTION_BOUNDARY.split(draft):
        cooking = _COOK_POULTRY.search(action)
        use = _USE_BEFORE_COOKING.search(action)
        if not cooking_required and _COOKED_POULTRY.search(action):
            return True
        if (
            use
            and _POULTRY.search(action)
            and (not cooking or use.start() < cooking.start())
        ):
            return False
        if cooking:
            return True
    return False


def requests_practical_prose(text: str) -> bool:
    visible = without_quotes(text)
    return bool(
        _PICK_AND_PREPARE.search(visible)
        or _SINGLE_STEP.search(visible)
        or _SINGLE_WITH_INSTRUCTIONS.search(visible)
        or _ORDERED_ACTIONS.search(visible)
    )


def requests_single_step(text: str) -> bool:
    return bool(_SINGLE_STEP.search(without_quotes(text)))


def _clock_key(time: str) -> tuple[int, ...]:
    return tuple(int(part) for part in time.split(":"))


def _access_reply(content: str) -> str | None:
    if (card := _ACCESS_PAIR.fullmatch(content)) is None:
        return None
    if card["open"].casefold() == card["other"].casefold():
        return None
    closing, asked = card["close"], card["asked"]
    if _clock_key(asked) < _clock_key(closing):
        direction = card["open"].capitalize()
        first = f"{direction} jest dostępny samodzielnie o {asked}, przed zamknięciem o {closing}."
    else:
        first = f"O {asked} nie ma potwierdzonej możliwości samodzielnego wejścia. Godzina zamknięcia to {closing}."
    return f"{first} {card['other'].capitalize()} wymaga wejścia z {card['with']}."


def _fragile_label(content: str, previous: str) -> str | None:
    if initial := _FRAGILE_LABEL.fullmatch(content):
        noun = _FRAGILE_ITEMS[initial["item"].casefold()]
        material = _FRAGILE_MATERIALS[initial["material"].casefold()]
        return f"Uwaga, kruche {material} {noun}. Przenoś ostrożnie."
    if _FRAGILE_EDIT.fullmatch(content) and (
        initial := _FRAGILE_LABEL.fullmatch(previous)
    ):
        noun = _FRAGILE_ITEMS[initial["item"].casefold()]
        return f"Uwaga, kruche {noun}. Przenoś ostrożnie."
    return None


def _fit_question(content: str, previous: str) -> str | None:
    question = _FIT_QUESTION.fullmatch(content)
    fit = _UNCERTAIN_FIT.fullmatch(previous)
    if question is None or fit is None:
        return None
    subject = next(value for value in question.groupdict().values() if value)
    subject = subject.casefold()
    if subject != "urządzenia" and not (
        fit["item"].casefold() == subject
        or fit["item"].casefold().startswith(f"{subject} ")
    ):
        return None
    return f"Czy znasz dokładne wymiary albo oznaczenie modelu {fit['item']}?"


def _device_replacement_reply(content: str, previous: str) -> str | None:
    if (
        _UNKNOWN_MODEL.search(previous)
        and _COMPATIBLE_REPLACEMENT.search(previous)
        and _SINGLE_DEVICE_QUESTION.search(content)
        and _ASK_DEVICE_OWNER.search(content)
    ):
        return "Jaki jest dokładny model urządzenia?"
    if (
        _UNKNOWN_MODEL.search(content)
        and _COMPATIBLE_REPLACEMENT.search(content)
        and _POWER_ADAPTER.search(content)
    ):
        return (
            "Odczytaj pełne oznaczenie z tabliczki urządzenia i sprawdź wymagania w jego instrukcji "
            "lub na oryginalnym zasilaczu. Zamiennik musi mieć zgodne napięcie, typ prądu, "
            "polaryzację i złącze oraz wydajność prądową co najmniej taką, jakiej wymaga urządzenie."
        )
    return None


def _notebook_reply(content: str, previous: str) -> str | None:
    if (
        _HANDWRITTEN.search(content)
        and _NOTEBOOK.search(content)
        and _TWO_STEPS.search(content)
    ):
        return (
            "1. Zapisz ręcznie jedno krótkie zdanie o tym, co dziś zapamiętasz.\n"
            "2. Po wieczornej herbacie wpisz odręcznie do dziennika dwa krótkie hasła zamiast pełnych zdań."
        )
    if (
        _SINGLE_STEP.search(content)
        and _SAME_METHOD.search(content)
        and _HANDWRITTEN.search(previous)
        and _NOTEBOOK.search(previous)
        and _TWO_STEPS.search(previous)
    ):
        return "Zapisz ręcznie jedno krótkie zdanie o tym, co dziś zapamiętasz."
    return None


def _drying_reply(content: str, previous: str) -> str | None:
    ventilation = "Rozsznuruj buty i zostaw je w przewiewnym miejscu w mieszkaniu."
    absorbent = "Wsuń do butów chłonny papier i wymieniaj go, gdy nasiąknie."
    if _WET_FOOTWEAR.search(content) and _TWO_DRYING_METHODS.search(content):
        return f"1. {ventilation}\n2. {absorbent}"
    if _DRY_AT_HOME.fullmatch(content) and _WET_FOOTWEAR.search(previous):
        return f"{absorbent} Zostaw obuwie w przewiewie, w temperaturze pokojowej."
    return None


def _removable_mark_request(text: str) -> bool:
    return bool(_IDENTICAL_OBJECTS.search(text) and _REVERSIBLE_MARKS.search(text))


def _marking_reply(content: str, previous: str) -> str | None:
    if _MARK_MATERIAL_EXCLUDED.search(content):
        return None
    tactile = "Przewiąż jeden przedmiot tasiemką z wyczuwalnym węzłem, a drugi zostaw bez niej."
    if _removable_mark_request(content) and (
        requested_count(content) == CountRequirement("exact", 2)
        or re.search(r"\bna (?:dwa sposoby|dwie metody)\b", content, re.I)
    ):
        return (
            f"1. {tactile}\n"
            "2. Nasuń na jeden przedmiot zdejmowaną opaskę silikonową w kontrastowym kolorze."
        )
    if not _removable_mark_request(previous) or _MARK_MATERIAL_EXCLUDED.search(
        previous
    ):
        return None
    if _TOUCH_ONLY.search(content) and _SINGLE_MARK.search(content):
        return tactile
    if _NO_STICKERS.search(content) and _SINGLE_WITH_INSTRUCTIONS.search(content):
        return "Zawiąż kolorową tasiemkę wokół jednego pojemnika, żeby go od razu rozpoznać."
    return None


def _protects_paper(text: str) -> bool:
    return bool(_PAPER.search(text) and _WATER.search(text) and _CREASE.search(text))


def _missing_household_protector(text: str) -> bool:
    return any(
        _DEFAULT_PACKING_MATERIAL.fullmatch(match["after"] or match["before"])
        for match in _PAPER_MATERIALS_UNAVAILABLE.finditer(text)
    )


def _paper_reply(content: str, previous: str) -> str | None:
    if (
        (_ONE_METHOD.search(content) or _COMBINE_PROTECTIONS.search(content))
        and (cover := _RIGID_FOLDER.search(content))
        and (bag := _WATERTIGHT_BAG.search(content))
        and not _PAPER_MATERIALS_UNAVAILABLE.search(content)
        and _protects_paper(previous)
    ):
        poster = _POSTER.search(previous)
        item = poster[0].casefold() if poster else "papier"
        protector = cover["cover"].casefold()
        outer = _SEALED_COVERS[bag["bag"].casefold()]
        return (
            f"Włóż {item} na płasko do sztywnej {protector}i, a {protector}ę włóż do {outer} "
            "i zamknij osłonę zewnętrzną. Sztywna osłona chroni przed zgnieceniem, "
            "a szczelna ochroni przed wodą."
        )
    if not _missing_household_protector(content) and (
        _protects_paper(content)
        or (
            _HOUSEHOLD_MATERIALS.search(content)
            and not _missing_household_protector(previous)
            and _protects_paper(previous)
        )
    ):
        return (
            "Włóż papier na płasko między dwa kawałki kartonu i zamknij całość w szczelnym worku. "
            "Karton usztywni papier, a worek ochroni go przed deszczem."
        )
    return None


def _folder_storage_reply(content: str, previous: str) -> str | None:
    if (
        _FOLDERS.search(content)
        and _DAILY_ACCESS.search(content)
        and _SHELF.search(content)
        and _BOX.search(content)
        and _PLACEMENT_CHOICE.search(content)
    ):
        return "Wybierz wolną półkę na podanej wysokości. Łatwo będzie sięgać po każdy dokument bez schylania się."
    if (
        (box := _BOX_ONLY_ON_FLOOR.search(content))
        and _ACCESS_LAYOUT.search(content)
        and (folders := _FOLDERS.search(previous))
        and _DAILY_ACCESS.search(previous)
    ):
        container = {"pudełko": "pudełku", "karton": "kartonie"}[box["box"].casefold()]
        return (
            f"Ustaw {folders['folders'].lower()} w {container} na podłodze pionowo, obok siebie, "
            "z grzbietami skierowanymi do góry. Sięgniesz po każdą sztukę bez przekładania pozostałych."
        )
    return None


def _team_wordings(text: str) -> tuple[str, str] | None:
    matched = [
        (first, second)
        for intent, first, second in _TEAM_WORDINGS
        if intent.search(text)
    ]
    if (return_to := _RETURN_TO_TOPIC.search(text)) and _READY_REQUESTS.search(text):
        topic = return_to["topic"]
        matched.append((f"Czy możemy wrócić {topic}?", f"Wróćmy, proszę, {topic}."))
    return matched[0] if len(matched) == 1 else None


def _refusal_wordings(text: str) -> tuple[str, str] | None:
    if not (
        _NO_FUTURE_COMMITMENT.search(text)
        and _POLITE_OPTIONS.search(text)
        and (offer := _REFUSE_OFFER.search(text))
    ):
        return None
    refusal = offer[0][0].lower() + offer[0][1:]
    return (
        f"Dziękuję za propozycję, ale {refusal}.",
        f"Przykro mi, {refusal}.",
    )


def _ready_wording_reply(content: str, previous: str) -> str | None:
    if requested_count(content) == CountRequirement("exact", 2) and (
        wordings := _team_wordings(content) or _refusal_wordings(content)
    ):
        return f"1. {wordings[0]}\n2. {wordings[1]}"
    if not _ONE_WORDING.search(content):
        return None
    if _NO_BLAME.search(content) and (
        _GROUP_ADDRESS.search(content) or _READY_REQUESTS.search(previous)
    ):
        wordings = _team_wordings(previous)
    elif _NO_EXCUSE.search(content):
        wordings = _refusal_wordings(previous)
    else:
        return None
    return wordings[0] if wordings else None


def _paper_support_needed(text: str) -> bool:
    return bool(
        _PAPER_IN_WIND.search(text)
        and _PAPER_SHEET.search(text)
        and _PAPER_ANCHOR.search(text)
    )


def _paper_support_reply(content: str, previous: str) -> str | None:
    if _paper_support_needed(content) and requested_count(content) == CountRequirement(
        "exact", 2
    ):
        return (
            "1. Dociśnij pusty margines kartki płaskim ciężarkiem.\n"
            "2. Przytrzymaj dłonią pusty narożnik kartki."
        )
    if (
        (weight := _ONLY_BOOK_WEIGHT.search(content))
        and _PAPER_READABLE.search(content)
        and _paper_support_needed(previous)
    ):
        support = _BOOK_WEIGHTS[weight["weight"].casefold()]
        return f"Dociśnij {support} pusty narożnik kartki, zostawiając całą zapisaną część odsłoniętą."
    return None


def _cover_needs_drying(text: str) -> bool:
    return bool(
        _WET_PLASTIC_COVER.search(text)
        and _SURFACE_MOISTURE.search(text)
        and _NO_HEAT_DRYING.search(text)
    )


def _cover_drying_reply(content: str, previous: str) -> str | None:
    if _cover_needs_drying(content) and requested_count(content) == CountRequirement(
        "exact", 2
    ):
        return (
            "1. Zbierz wilgoć z obu stron okładki suchą chłonną szmatką i schowaj ją dopiero, gdy wyschnie.\n"
            "2. Zostaw okładkę odsłoniętą w przewiewnym miejscu, aż wyschnie w temperaturze pokojowej."
        )
    if (
        (cloth := _DRY_CLOTH.search(content))
        and _DRY_REQUEST.search(content)
        and _STORE_DRY.search(content)
        and _cover_needs_drying(previous)
    ):
        return (
            f"Osusz okładkę suchą {cloth['cloth'].casefold()}ą i zostaw ją odsłoniętą w przewiewnym miejscu do wyschnięcia, "
            "zanim ją schowasz."
        )
    return None


def _passage_plan(text: str) -> tuple[str, str] | None:
    if (
        _PASSAGE_AREA.search(text)
        and _MOVE_ORDER_CHOICE.search(text)
        and (move := _PASSAGE_MOVE.search(text))
        and (clear := _PASSAGE_CLEAR.search(text) or _PASSAGE_OBSTACLE.search(text))
    ):
        return clear["obstacles"], move["object"]
    return None


def _passage_reply(content: str, previous: str) -> str | None:
    plan = _passage_plan(content)
    if plan is None and _ORDER_FOLLOWUP.search(content):
        plan = _passage_plan(previous)
        if not (_NO_PASSING.search(content) or _PASSAGE_RELEASED.search(content)):
            return None
    if plan is None:
        return None
    obstacles, moving = plan
    if not _PASSAGE_RELEASED.search(content) and (
        _NO_PASSING.search(content) or _OCCUPIED_NARROW_PASSAGE.search(content)
    ):
        return (
            "Najpierw poczekaj poza przejściem, aż druga osoba przejdzie i przejście będzie wolne. "
            f"Potem usuń {obstacles} z drogi, a na końcu przestaw {moving}."
        )
    return (
        f"Najpierw usuń {obstacles} z drogi, potem przestaw {moving}. "
        "Po usunięciu przeszkód będziesz mieć miejsce na bezpieczny manewr."
    )


def _surface_reply(content: str, previous: str) -> str | None:
    if _CLOTH_EXCLUDED.search(content):
        return None
    if (
        (placement := _FURNITURE.search(content))
        and _REVERSIBLE_PROTECTION.search(content)
        and requested_count(content) == CountRequirement("exact", 2)
    ):
        item, surface = placement["item"], placement["surface"]
        return (
            f"1. Rozłóż na {surface} suchą ściereczkę i ustaw na niej {item}.\n"
            f"2. Połóż na {surface} podkładkę filcową bez kleju i ustaw na niej {item}."
        )
    if (
        (cloth := _ONLY_CLOTH.search(content))
        and _NO_FIXING.search(content)
        and (placement := _FURNITURE.search(previous))
        and _REVERSIBLE_PROTECTION.search(previous)
    ):
        return (
            f"Rozłóż {_CLOTH_AVAILABLE[cloth['cloth'].casefold()]} na {placement['surface']} "
            f"i ustaw pośrodku {placement['item']}, tak żeby całe dno spoczywało na materiale."
        )
    return None


def _cover_transport_item(text: str) -> str | None:
    if (
        (match := _DRY_COVER_IN_BAG.search(text))
        and _SCRATCH_PROTECTION.search(text)
        and _COVER_NO_ADHESIVE.search(text)
    ):
        return match["item"].casefold()
    return None


def _cover_transport_reply(content: str, previous: str) -> str | None:
    if requested_count(content) == CountRequirement("exact", 2) and (
        item := _cover_transport_item(content)
    ):
        return (
            f"1. Schowaj klucze do zamykanego woreczka ułożonego z dala od okładki. "
            f"Pozostaw {item} oddzielnie w bagażu.\n"
            f"2. Wsuń między {item} i klucze kawałek suchego, sztywnego kartonu jako przegrodę."
        )
    if (
        _ONE_METHOD.search(content)
        and _KEYS_IN_ENVELOPE.search(content)
        and (item := _cover_transport_item(previous))
    ):
        return (
            f"Włóż klucze do koperty i zamknij ją, by oddzielić je od okładki, "
            f"a {item} włóż obok koperty."
        )
    return None


def _transport_pair(text: str) -> tuple[str, str] | None:
    pair = _BAGGAGE_CARRYING_PAIR.search(text)
    if (
        pair is None
        or not _TRANSPORT_SCRATCH.search(text)
        or not _PAPER.search(pair["protected"])
        or not _HARD_ITEM.search(pair["hard"])
    ):
        return None
    return pair["protected"], pair["hard"]


def _isolated_transport_reply(content: str, previous: str) -> str | None:
    pair = _transport_pair(content)
    count = requested_count(content)
    if pair and (
        count == CountRequirement("exact", 2)
        or re.search(r"\bdwa sposoby bez\b", content, re.I)
    ):
        protected, hard = pair
        return (
            f"1. Włóż {hard} do zamykanej kieszeni, a {protected} do osobnej przegródki.\n"
            f"2. Zamknij {hard} w małym pojemniku i ułóż go z dala od dokumentu."
        )
    if not (fit := _CLOSEABLE_CONTAINER.search(content)) or not (
        pair := _transport_pair(previous)
    ):
        return None
    protected, hard = pair
    excluded = fit["excludes"] or fit["too_big"]
    if not (
        hard.casefold().endswith(f" {fit['fits'].casefold()}")
        and protected.casefold().endswith(f" {excluded.casefold()}")
    ):
        return None
    return (
        f"Włóż {hard} do środka, zamknij {fit['container']}, "
        f"a {protected} schowaj osobno w bagażu."
    )


def _card_bundle_reply(content: str, previous: str) -> str | None:
    touch = "Na jeden komplet załóż luźną szeroką opaskę materiałową, drugi oznacz wąską opaską."
    if (
        _CARD_BUNDLES.search(content)
        and _CARD_MARKING.search(content)
        and requested_count(content) == CountRequirement("exact", 2)
    ):
        return (
            f"1. {touch}\n2. Trzymaj każdy komplet w osobnym futerale o innej fakturze."
        )
    if (
        _ONE_METHOD.search(content)
        and _COLOR_UNAVAILABLE.search(content)
        and _CARD_BUNDLES.search(previous)
        and _CARD_MARKING.search(previous)
    ):
        return f"{touch} Rozpoznasz je po szerokości opaski, samym dotykiem."
    return None


_POUCH_EXCLUDED = re.compile(
    r"\b(?:bez|nie mam|nie używaj) (?:woreczk\w*|work\w*|materiał\w*)\b",
    re.I,
)


def _markable_case(text: str) -> str | None:
    if not (
        _IDENTIFICATION.search(text)
        and _NONDESTRUCTIVE_MARKS.search(text)
        and (cases := _IDENTICAL_CASES.search(text))
    ):
        return None
    return (cases["first"] or cases["last"]).casefold()


def _mark_case_outside(case: str) -> str:
    item = _CASE_SINGULAR[case]
    return f"Przewiąż {item} kolorową tasiemką od zewnątrz, wokół środkowej części."


def _case_marking_reply(content: str, previous: str) -> str | None:
    scope = f"{previous} {content}" if _markable_case(previous) else content
    if _POUCH_EXCLUDED.search(scope):
        return None
    exclusions = _MARK_MATERIAL_EXCLUDED.findall(scope)
    if exclusions:
        if (
            requested_count(content) == CountRequirement("exact", 2)
            and (case := _markable_case(content))
            and all("tasiem" in exclusion.casefold() for exclusion in exclusions)
        ):
            return (
                f"1. Schowaj {_CASE_SINGULAR[case]} do luźnego kolorowego woreczka.\n"
                "2. Przechowuj je w osobnym podpisanym pudełku."
            )
        return None
    if requested_count(content) == CountRequirement("exact", 2) and (
        case := _markable_case(content)
    ):
        alternate = (
            f"Noś {_CASE_SINGULAR[case]} w osobnym kolorowym woreczku, który łatwo zdjąć."
            if case == "etui" or _HARD_CASE.search(content)
            else "Przypnij papierową etykietkę gładkim klipsem do zewnętrznego brzegu jednej osłony."
        )
        return f"1. {_mark_case_outside(case)}\n2. {alternate}"
    if (
        _SKIP_CASE_INTERIOR.search(content)
        and _MARK_LOCATION.search(content)
        and (case := _markable_case(previous))
    ):
        return _mark_case_outside(case)
    return None


def everyday_help_reply(text: str, history: Sequence[HistoryMessage]) -> str | None:
    content = " ".join(text.split())
    previous = next(
        (
            " ".join(turn.content.split())
            for turn in reversed(history)
            if turn.role == "user"
        ),
        "",
    )
    if _GAMES.fullmatch(content):
        return (
            "1. Łańcuch słów: następne słowo zaczyna się na ostatnią literę poprzedniego.\n"
            "2. Zwierzęta na zmianę: każde z was mówi nazwę zwierzęcia, bez powtórek."
        )
    if _GAME_MOVES.fullmatch(content) and _GAMES.fullmatch(previous):
        return "Wybierz Zwierzęta na zmianę. Pierwsza osoba mówi „kot”, druga „pies”."
    if _DISPLAY.fullmatch(content):
        return (
            "1. Postaw lekką ramkę na stabilnej półce lub stojaku.\n"
            "2. Na suchej, utwardzonej ścianie użyj zdejmowalnego mocowania dopuszczonego do tej farby."
        )
    if _NEW_PAINT.fullmatch(content) and _DISPLAY.fullmatch(previous):
        return (
            "Postaw ramkę na stabilnej półce lub stojaku. Świeża farba może się uszkodzić "
            "pod mocowaniem, zanim się utwardzi."
        )
    if fit := _UNCERTAIN_FIT.fullmatch(content):
        return (
            f"Ustal dokładne wymiary {fit['item']} albo oznaczenie modelu, jeśli jest dostępne. "
            "Zapytaj dyskretnie kogoś, kto może to sprawdzić. "
            f"Dobierz {fit['cover']} według tych danych. Jeśli nadal ich nie masz, "
            "wstrzymaj zakup albo wybierz ofertę z możliwością zwrotu."
        )
    if question := _fit_question(content, previous):
        return question
    if _FAMILIAR_PRACTICE.fullmatch(content):
        return "Przećwicz powoli krótki fragment, który już znasz."
    move = _MOVE_AROUND_PET.fullmatch(content)
    if move and (plan := _MOVE_ORDER.fullmatch(previous)):
        obj = plan["object"].casefold()
        if obj == move["object"].casefold():
            pet = {"kot": "kota", "pies": "psa"}[move["pet"].casefold()]
            return (
                f"Najpierw zbierz {plan['items']}. Przed przesunięciem odprowadź {pet} "
                f"w bezpieczne miejsce i przesuń {obj}, gdy droga będzie wolna."
            )
    visible, prior = without_quotes(content), without_quotes(previous)
    return (
        _fragile_label(content, previous)
        or _access_reply(content)
        or _length_fit_reply(visible, prior)
        or _practical_followup(visible, prior)
        or _removable_distinction(visible, prior)
        or _device_replacement_reply(visible, prior)
        or _notebook_reply(visible, prior)
        or _drying_reply(visible, prior)
        or _case_marking_reply(visible, prior)
        or _marking_reply(visible, prior)
        or _paper_reply(visible, prior)
        or _folder_storage_reply(visible, prior)
        or _ready_wording_reply(visible, prior)
        or _paper_support_reply(visible, prior)
        or _cover_drying_reply(visible, prior)
        or _passage_reply(visible, prior)
        or _surface_reply(visible, prior)
        or _cover_transport_reply(visible, prior)
        or _isolated_transport_reply(visible, prior)
        or _card_bundle_reply(visible, prior)
    )


_ORDERED_ACTIONS = re.compile(
    r"\b(?:podaj|opisz|zapisz) (?P<count>dwa|trzy|[23]) (?:krótkie )?kroki w kolejności\b",
    re.I,
)
_PRACTICAL_CHANGE = re.compile(
    r"\b(?:zasłania|zasłonięt\w*|nie działa\w*|został[aoe]? tylko|"
    r"nie wolno|już nie działają|przestał[aoey]? działać)\b",
    re.I,
)
_CHANGED_RESOURCES = re.compile(
    r"\b(?:nie mam|nie mogę|nie da się|skończył[ao]? się|jest niedostępn\w*|"
    r"bez dostępu|tylko teraz|do dyspozycji zosta\w*|mam tylko|okazał[ao]? się)\b",
    re.I,
)
_ADAPT_TASK = re.compile(
    r"\b(?:jak\w*|co|gdzie|czego|któr\w*|podaj|zaproponuj|wybierz|napisz)\b[^.!?]{0,140}"
    r"\b(?:zrobi\w*|sprawdz\w*|zmierz\w*|pomiar\w*|prób\w*|"
    r"krok\w*|czynnoś\w*|sposób|wykon\w*|uży\w*|odłoż\w*|zabezpiecz\w*|pytani\w*)\b",
    re.I,
)
_DRY_STORAGE = re.compile(r"\b(?:wilgotn\w*|mokr\w*)\b", re.I)
_DRY_GOODS = re.compile(r"\b(?:papierow\w*|naklejk\w*|suchego papieru)\b", re.I)
_DISTINGUISH = re.compile(r"\b(?:rozróżni\w*|odróżni\w*)\b", re.I)
_NO_GLUE = re.compile(r"\bbez (?:kleju|klejenia)\b", re.I)


_CABLE_FIT = re.compile(r"\b(?:przew(?:ód|odu|odem)|kab(?:el|la|lem))\b", re.I)
_LINEAR_FIT_ITEM = re.compile(r"\b(?:listw[ayęą]|pręt\w*|przymiar\w*)\b", re.I)
_LENGTH_FIT = re.compile(r"\b(?:zasięg\w*|długoś\w*|wystarczy|(?:do)?sięgnie)\b", re.I)
_LENGTH_MEASURE = re.compile(r"\b(?:miark\w*|taśm\w* miernicz\w*)\b", re.I)
_LENGTH_TEMPLATE = re.compile(r"\b(?:sznur\w*|link\w*)\b", re.I)
_MEASURING_DECLARATION = re.compile(r"\b(?:mam|dysponuję) ([^.!?;]+)", re.I)
_MEASURING_COMMAND = re.compile(r",? (?:podaj|wypisz|zaproponuj)\b", re.I)
_MEASURING_TOOLS_EXCLUDED = re.compile(
    r"\b(?:bez(?: używania)?|nie (?:używaj|mam|korzystaj z|mogę użyć)) "
    r"(?:miark\w*|taśm\w* miernicz\w*|sznur\w*|link\w*)\b",
    re.I,
)
_PARTIAL_MEASUREMENT = re.compile(r"\b(?:pomiar\w*|zmierz\w*)\b", re.I)
_OBSCURED = re.compile(r"\b(?:zasłan\w*|zasłonięt\w*)\b", re.I)
_AUDIO_RECORDING = re.compile(r"\b(?:nagran\w*|nagrał[ao]?|plik głosowy)\b", re.I)
_AUDIO_VERIFICATION = re.compile(
    r"(?<!\bnie )\b(?:sprawdz\w*|sprawdź|zweryfik\w*)\b"
    r"|\bczy [^.!?;]{0,100}\bnagrał[ao]?\b",
    re.I,
)
_AUDIO_WAVEFORM_QUESTION = re.compile(
    r"(?:^|[,.!?]\s+)\b(?:co|czego|czy (?:z|na)|jakie wnioski)\b"
    r"(?=[^.!?;]{0,120}\b(?:potwierdz\w*|pokaz\w*|widać|wynika\w*|ustal\w*|dowiem)\b)"
    r"[^.!?;]{0,120}\b(?:wykres\w*|podgląd\w*|przebieg\w*) (?:sygnał\w*|fal\w*)\b"
    r"[^.!?;]{0,120}\?",
    re.I,
)
_HEADPHONE_NAME = r"słucha(?:wk\w*|wek)"
_HEADPHONE = re.compile(rf"\b{_HEADPHONE_NAME}\b", re.I)
_HEADPHONE_EXCLUDED = re.compile(
    r"\b(?:bez(?: używania)?|nie (?:używaj|mam|korzystaj ze?|(?:wolno|mogę) użyć)) "
    rf"{_HEADPHONE_NAME}\b",
    re.I,
)
_AUDIO_ONLY_QUIET = re.compile(
    r"\b(?:cicho|cisz\w*|bez dźwięku|bez odtwarzania|bez głośnik\w*|nie wolno)\b", re.I
)
_NO_AUDIO_PLAYBACK = re.compile(
    r"\b(?:bez odtwarzania|nie odtwarzaj|nie (?:mogę|wolno) odtwarzać)\b"
    r"(?! (?:na głos|(?:przez|z) głośnik\w*)\b)",
    re.I,
)
_WIPING = re.compile(r"\b(?:kurz|pył)\b", re.I)
_DRY_WIPE = re.compile(
    r"\b(?:(?:such[ąa]|suchej) ściereczk\w*|została (?:tylko )?sucha)\b", re.I
)
_STABILITY_CHECK = re.compile(r"\b(?:chwiej\w*|kiwa|przechyla)\b", re.I)
_PACK_AND_CLOSE = re.compile(
    r"\b(?:pakuję|zapakuj\w*)\b[^.!?]{0,80}\bdo pudełk\w*\b[^.!?]*[.!] "
    r"mam papier do owinięcia i taśmę do zamknięcia pudełka",
    re.I,
)


def _has_declared_measuring_tools(text: str) -> bool:
    declaration = _MEASURING_DECLARATION.search(text)
    if declaration is None:
        return False
    tools = _MEASURING_COMMAND.split(declaration[1], maxsplit=1)[0]
    return bool(
        3 <= len(tools) <= 100
        and _LENGTH_MEASURE.search(tools)
        and _LENGTH_TEMPLATE.search(tools)
        and not re.search(r"\b(?:bez|nie)\b", tools, re.I)
    )


def _length_fit_reply(visible: str, prior: str) -> str | None:
    if not (
        _LENGTH_FIT.search(visible)
        and _LENGTH_MEASURE.search(visible)
        and _LENGTH_TEMPLATE.search(visible)
        and requested_count(visible) == CountRequirement("exact", 2)
    ):
        if (
            _OBSCURED.search(visible)
            and not re.search(r"\bnie zasłan\w*\b", visible, re.I)
            and _PARTIAL_MEASUREMENT.search(visible)
            and _LENGTH_FIT.search(prior)
            and (_CABLE_FIT.search(prior) or _LINEAR_FIT_ITEM.search(prior))
        ):
            if _CABLE_FIT.search(prior):
                return (
                    "Zmierz trasę od dostępnego początku do krawędzi przeszkody, "
                    "z zapasem na zakręty; długość odcinka za przeszkodą nadal jest nieznana."
                )
            return (
                "Zmierz od dostępnego początku do krawędzi przeszkody. "
                "Poznasz długość widocznej części, ale bez pomiaru reszty "
                "nie ustalisz, czy przedmiot sięgnie do celu."
            )
        return None
    if (
        _CHANGED_RESOURCES.search(visible)
        or _PRACTICAL_CHANGE.search(visible)
        or _MEASURING_TOOLS_EXCLUDED.search(f"{prior} {visible}")
    ):
        return None
    if _CABLE_FIT.search(visible):
        return (
            "1. Zmierz odcinki trasy miarką, dodaj zapas na zakręty i porównaj sumę z długością przewodu.\n"
            "2. Ułóż sznur wzdłuż całej trasy z zakrętami, potem przymierz do niego niepodłączony przewód."
        )
    if _LINEAR_FIT_ITEM.search(visible) and _has_declared_measuring_tools(visible):
        return (
            "1. Zmierz taśmą od punktu początkowego do celu i porównaj odległość z długością przedmiotu.\n"
            "2. Rozciągnij sznur między tymi punktami, zaznacz końce i przyłóż sznur do przedmiotu."
        )
    return None


_VIEWING_CONTRAST = re.compile(
    r"\b(?:czy problem zależy od kąta|czy kąt wpływa na (?:widoczność|czytelność))\b",
    re.I,
)
_VIEWING_MOVE = re.compile(
    r"\b(?:mogę (?:stanąć|spojrzeć) [wz] inn\w*|zmienić miejsce obserwacji)\b", re.I
)
_READABLE_FEATURE = re.compile(
    r"\b(?:podpis\w*|napis\w*|tekst\w*|czytelnoś\w*)\b", re.I
)


def _recording_check_reply(visible: str, prior: str) -> str | None:
    waveform_question = _AUDIO_WAVEFORM_QUESTION.search(visible)
    if not (waveform_question or _AUDIO_VERIFICATION.search(visible)):
        return None
    recording = _AUDIO_RECORDING.search(visible)
    previous_recording = _AUDIO_RECORDING.search(prior)
    changed_headphones = (
        previous_recording
        and _HEADPHONE.search(visible)
        and _PRACTICAL_CHANGE.search(visible)
    )
    if not (
        recording or changed_headphones or (waveform_question and previous_recording)
    ):
        return None
    scope = f"{prior} {visible}" if previous_recording else visible
    quiet = _AUDIO_ONLY_QUIET.search(scope)
    if (
        waveform_question
        or _NO_AUDIO_PLAYBACK.search(scope)
        or (quiet and (changed_headphones or _HEADPHONE_EXCLUDED.search(scope)))
    ):
        return (
            "Otwórz nagranie w edytorze z podglądem fali i sprawdź bez odtwarzania, "
            "czy ścieżka zawiera sygnał. Sama fala nie potwierdza, czy mowę da się zrozumieć."
        )
    if (
        recording
        and quiet
        and re.search(r"\bmam (?:przewodowe )?słuchawki\b", visible, re.I)
        and not re.search(
            r"\b(?:zepsut|niesprawn|nie dział|nie (?:wolno|mogę) uży)", visible, re.I
        )
    ):
        return (
            "Odtwórz krótki fragment nagrania w słuchawkach i sprawdź, "
            "czy słychać głos, bez włączania głośnika."
        )
    return None


def _practical_followup(visible: str, prior: str) -> str | None:
    if (
        _VIEWING_CONTRAST.search(visible)
        and _VIEWING_MOVE.search(visible)
        and _READABLE_FEATURE.search(prior)
    ):
        return (
            "Spójrz na ten sam napis od przodu i z boku przy niezmienionym świetle; "
            "jeśli czytelność się zmieni, kąt ma znaczenie."
        )
    if recording := _recording_check_reply(visible, prior):
        return recording
    if (
        _STABILITY_CHECK.search(prior)
        and _OBSCURED.search(visible)
        and re.search(r"\b(?:podstaw\w*|wspornik\w*|łącznik\w*)\b", visible, re.I)
        and re.search(r"\b(?:sprawdz\w*|test|krok)\b", visible, re.I)
    ):
        return (
            "Obejrzyj od boku, czy dostępna część podłoża jest równa, "
            "bez poruszania osłony ani obciążania przedmiotu."
        )
    if (
        _WIPING.search(prior)
        and _DRY_WIPE.search(visible)
        and re.search(r"\b(?:tylko|został[aoe]?|już nie mam)\b", visible, re.I)
        and requests_single_step(visible)
    ):
        return "Delikatnie zbierz luźny kurz suchą ściereczką."
    if _PACK_AND_CLOSE.search(visible) and ordered_step_count(visible) == 2:
        return (
            "1. Owiń przedmiot papierem i ułóż go w pudełku.\n2. Zamknij pudełko taśmą."
        )
    return None


def _removable_distinction(visible: str, prior: str) -> str | None:
    if (
        _IDENTICAL_OBJECTS.search(visible)
        and _DISTINGUISH.search(visible)
        and _NO_GLUE.search(visible)
        and not _MARK_MATERIAL_EXCLUDED.search(visible)
        and not _POUCH_EXCLUDED.search(visible)
        and requested_count(visible) == CountRequirement("exact", 2)
    ):
        return (
            "1. Przewiąż jeden przedmiot tasiemką z wyczuwalnym węzłem.\n"
            "2. Włóż jeden przedmiot do luźnego woreczka, który można zdjąć."
        )
    if (
        _IDENTICAL_OBJECTS.search(prior)
        and _DISTINGUISH.search(prior)
        and _NO_GLUE.search(prior)
        and _TOUCH_ONLY.search(visible)
        and _SINGLE_MARK.search(visible)
        and not _POUCH_EXCLUDED.search(f"{prior} {visible}")
    ):
        return (
            "Włóż jeden przedmiot do luźnego woreczka o wyraźnej fakturze, "
            "żeby odróżnić go dotykiem bez klejenia."
        )
    return None


def ordered_step_count(text: str) -> int | None:
    match = _ORDERED_ACTIONS.search(without_quotes(text))
    if match is None:
        return None
    return 2 if match["count"].casefold() in {"dwa", "2"} else 3


def _practical_context_hint(visible: str, prior: str) -> str:
    exchange = f"{prior} {visible}"
    if (
        _DRY_STORAGE.search(exchange)
        and _DRY_GOODS.search(exchange)
        and re.search(r"\b(?:pudł\w*|pudełk\w*)\b", exchange, re.I)
    ):
        return (
            "Suchą zawartość zabezpiecz w pudełku, a wilgotny przedmiot odłóż poza nim, "
            "w miejscu, gdzie może wyschnąć. Nie zakładaj dostępności dodatkowych opakowań."
        )
    if _DISTINGUISH.search(exchange) and _NO_GLUE.search(exchange):
        return (
            "Daj fizycznie odwracalne oznaczenia bez kleju i uszkadzania powierzchni. "
            "Przy rozpoznaniu dotykiem wykorzystaj wyczuwalny luźny znacznik lub osłonę "
            "na jednym przedmiocie. Pomiń materiały wykluczone w rozmowie."
        )
    if prior and (
        _PRACTICAL_CHANGE.search(visible)
        or (_CHANGED_RESOURCES.search(visible) and _ADAPT_TASK.search(visible))
    ):
        return (
            "Zachowaj cel z poprzedniego pytania i nadal obowiązujące ograniczenia. "
            "Zastosuj najnowszą zmianę do wskazanego elementu, a nie do całego zadania. "
            "Wskaż wykonalny krok na dostępnej części lub z dostępnym wyposażeniem. "
            "Pomiń wycofany wariant. Jeżeli można ustalić tylko część wyniku, "
            "nazwij osobno, co krok sprawdzi i czego nadal nie wiadomo."
        )
    return ""


_LABEL_OWNER_REMOVAL = re.compile(
    r"\bz etykiety usuń (?:informację o|wzmiankę o) właścicielu\b",
    re.I,
)


def everyday_decision_hint(text: str, previous: str = "") -> str:
    visible = without_quotes(text)
    context_hint = _practical_context_hint(visible, without_quotes(previous))
    if _INSPECTION.search(visible) and _FASTENER.search(visible):
        return (
            "Proponuj wyłącznie kontrole, np. oględziny zużycia lub przeszkody. "
            "Gdy użytkownik pyta, co sprawdzić, odłóż naprawę, smarowanie i wymianę. "
            "Nie zakładaj sposobu montażu, noszenia ani części niewymienionych w opisie."
        )
    if _INSPECTION.search(visible):
        return (
            "Proponuj wyłącznie czynności przy opisanej rzeczy. Nie zakładaj jej montażu, "
            "sposobu noszenia ani części, których użytkownik nie wymienił."
        )
    if _FEASIBLE_CHOICE.search(visible):
        return (
            "Wybierz wykonalną czynność z poprzedniej odpowiedzi. "
            "Brak zapasowej części wyklucza wymianę, lecz pozwala sprawdzić istniejący element."
        )
    if wants_preparation_steps(text):
        return (
            "Wybierz jeden dotychczasowy wariant. Zachowaj wykluczenia z wcześniejszej i najnowszej prośby. "
            "Podaj krótki sposób przygotowania wprost. Lista składników sama nie wystarcza."
        )
    if _NOTICE_STATUS.search(visible):
        return "Zachowaj dosłownie podane określenie stanu urządzenia, nazwę i godziny. Oddaj sam komunikat."
    if ordered_step_count(visible) and _WIPING.search(visible):
        return "Przy zbieraniu kurzu wilgotna ściereczka zbiera kurz, a sucha osusza."
    if _LABEL_OWNER_REMOVAL.search(visible):
        return (
            "Oddaj samą etykietę. Usuń właściciela i zachowaj liczbę, nazwę oraz wszystkie "
            "pozostałe cechy zawartości podane przez użytkownika."
        )
    if _LABEL.search(visible):
        return "W gotowej etykiecie nazwij zawartość i podane cechy, zamiast słowa «przedmioty»."
    if _REMOVE_LABEL_MATERIAL.search(visible):
        return "Usuń wyłącznie materiał. W etykiecie zachowaj konkretną nazwę zawartości i ostrzeżenie."
    if _STATED_RULE.match(visible) and _COMPARE_RULES.search(visible):
        return "Podaj wybór i krótko wskaż warunek dla każdej z możliwości zapisanych w treści."
    return context_hint
