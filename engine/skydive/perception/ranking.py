"""Rank and trim an element table by the request (T7.1, #127).

A big app (a mail client, an IDE, a browser) sends a long table, and the row
the task needs gets lost in the middle of it. Over the row budget, the prompt
carries the rows that best match the task text and the last note, by word and
near-word overlap with each row's names and value, and, worth less, by related
words from a small table of common control words ("remove" for Delete, "bin"
for Trash); the focused element, rows in a dialog, rows the task quotes and
rows acted on recently are always kept.

Under the budget nothing changes: same rows, same order. Trimming only hides
rows from the prompt. Numbers (`#N`) are never changed, and the parser and the
safety gate keep the whole table, so a line naming a hidden row still parses
and is still checked against that row.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache

from skydive.control.grammar import element_dialog, element_name, element_names, element_role

DEFAULT_BUDGET = 80
# Words that say nothing about which control to use, in the languages the
# risk-word lists cover. Short on purpose: a missed stop word only adds a
# little noise to a score.
STOP_WORDS = frozenset(
    "a an and at by for from in into it its of on or the this that to with my me please then "
    "le la les un une des du de et en au aux sur pour dans ce cette mon ma mes "
    "el los las una unos y en con para por mi este esta "
    "der die das ein eine und im in mit auf für zu dem den des mein meine "
    "il lo gli una e di da con per su mio mia questo questa "
    "o os as um uma e de do da em com para por meu minha este esta".split()
)
_WORD = re.compile(r"\w+", re.UNICODE)

# Common words for the same control, one group per line (P-13). A request
# word in a group (or near one: "deleted", "archiving") counts as a related
# word for every other word in its group. Generic UI vocabulary, mostly
# English, with the main verbs in the languages of STOP_WORDS; kept short so a
# related word adds signal, not noise. A word may sit in more than one group.
RELATED_GROUPS: tuple[frozenset[str], ...] = tuple(
    frozenset(line.split())
    for line in """
    delete remove erase discard destroy trash bin supprimer effacer borrar eliminar loschen entfernen cancellare excluir apagar
    trash bin wastebasket garbage rubbish recycle deleted corbeille papelera papierkorb cestino lixeira
    reply answer respond repondre responder antworten rispondere
    forward fwd transferer reenviar weiterleiten inoltrare encaminhar
    junk spam
    archive archiver archivar archivieren archiviare arquivar
    search find lookup seek rechercher chercher buscar suchen cercare procurar
    settings preferences prefs options configuration config setup parametres ajustes einstellungen impostazioni configuracoes
    close dismiss exit quit fermer cerrar schliessen chiudere fechar
    cancel abort stop annuler cancelar abbrechen annullare
    ok okay confirm accept yes done apply valider confirmar bestatigen conferma
    save store enregistrer guardar speichern salvare salvar
    open launch ouvrir abrir offnen aprire
    new create add compose plus nouveau nuevo crear neu erstellen nuovo creare novo criar
    compose write draft rediger escribir schreiben scrivere escrever
    edit modify change rename modifier editar bearbeiten modificare
    copy duplicate copier copiar kopieren copiare
    paste insert coller pegar einfugen incolla colar
    undo revert annuler deshacer ruckgangig annulla desfazer
    refresh reload update actualiser actualizar aktualisieren aggiorna atualizar
    download fetch telecharger descargar herunterladen scarica baixar
    upload attach attachment joindre adjuntar anhangen allega anexar
    send submit post envoyer enviar senden invia
    back previous prev return retour atras zuruck indietro voltar
    next continue proceed suivant siguiente weiter avanti proximo
    login signin logon log connexion
    logout signout logoff disconnect deconnexion
    help support faq aide ayuda hilfe aiuto ajuda
    home start main accueil inicio startseite
    favorite favourite star bookmark like heart favori favorito
    flag mark important
    profile account user avatar compte cuenta konto conta
    notifications alerts alert bell
    email mail courriel correo
    folder directory mailbox dossier carpeta ordner cartella pasta
    photo image picture pic imagen bild immagine imagem
    contacts people addressbook
    minimize hide minimise
    maximize fullscreen maximise zoom expand
    collapse fold shrink
    enable activate activer activar aktivieren attiva ativar
    disable deactivate off desactiver desactivar deaktivieren disattiva desativar
    select choose pick check tick
    move transfer relocate deplacer mover verschieben sposta
    sort order arrange trier ordenar sortieren ordina
    filter refine filtrer filtrar filtern filtra
    block ban bloquer bloquear blockieren blocca
    buy purchase checkout cart basket acheter comprar kaufen compra
    play resume lire reproducir abspielen riproduci reproduzir
    pause hold
    mute silence unmute
    volume sound audio
    print printer imprimer imprimir drucken stampa
    share partager compartir teilen condividi compartilhar
    """.strip().splitlines()
)
_RELATED_INDEX: dict[str, frozenset[str]] = {}
for _group in RELATED_GROUPS:
    for _w in _group:
        _RELATED_INDEX[_w] = _RELATED_INDEX.get(_w, frozenset()) | _group
del _group, _w
# A request word that names a kind of control, and the client's role names
# (element_role, folded) it stands for.
ROLE_WORDS: dict[str, frozenset[str]] = {
    "field": frozenset({"textfield", "textarea", "searchfield", "securetextfield", "combobox", "edit", "entry"}),
    "box": frozenset({"textfield", "textarea", "searchfield", "combobox", "checkbox"}),
    "checkbox": frozenset({"checkbox"}),
    "dropdown": frozenset({"popupbutton", "combobox", "menubutton"}),
    "menu": frozenset({"menu", "menubutton", "menuitem", "menubaritem", "popupbutton"}),
    "link": frozenset({"link"}),
    "tab": frozenset({"tab", "radiobutton"}),
    "toggle": frozenset({"checkbox", "switch", "togglebutton"}),
    "switch": frozenset({"checkbox", "switch", "togglebutton"}),
    "slider": frozenset({"slider"}),
    "button": frozenset({"button", "popupbutton", "menubutton", "togglebutton"}),
}
_QUOTED = re.compile(r"[\"“”«»„]([^\"“”«»„]{1,80})[\"“”«»„]")


def fold(s: str) -> str:
    """Case-folded, accents dropped: "Archivér" reads as "archiver"."""
    s = unicodedata.normalize("NFKD", s.casefold())
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def words(s: str) -> set[str]:
    return {w for w in _WORD.findall(fold(s)) if (len(w) > 1 or w.isdigit()) and w not in STOP_WORDS}


def _near(a: str, b: str) -> bool:
    """One word close to another: a shared prefix of four letters or more
    ("archive" and "archived"), or nearly the same spelling ("Arhive")."""
    la, lb = len(a), len(b)
    if min(la, lb) >= 4 and (a.startswith(b) or b.startswith(a)):
        return True
    if min(la, lb) < 5 or not _could_match(a, b):
        return False
    return SequenceMatcher(None, a, b).ratio() >= 0.8


def _could_match(a: str, b: str) -> bool:
    """False when ratio() of the two surely stays under 0.8. ratio() is
    2 * matches / (len(a) + len(b)), and matches are at most the shorter
    length (real_quick_ratio) and at most the letters the two have in common
    (quick_ratio): both bounds, counted without building a SequenceMatcher,
    which is what took the time against hundreds of index words."""
    total = len(a) + len(b)
    if 10 * min(len(a), len(b)) < 4 * total:
        return False
    left: dict[str, int] = {}
    for ch in a:
        left[ch] = left.get(ch, 0) + 1
    shared = 0
    for ch in b:
        if left.get(ch, 0) > 0:
            left[ch] -= 1
            shared += 1
    return 10 * shared >= 4 * total


# A pure function of a request word, asked again on every turn: cached.
# Only request words are kept (the user's own task text), never app text.
@lru_cache(maxsize=4096)
def related_words(w: str) -> frozenset[str]:
    """The words RELATED_GROUPS puts with `w` (or with a word near it), less
    `w` itself; empty for a word in no group."""
    found = _RELATED_INDEX.get(w)
    if found is None:
        found = frozenset().union(*(g for k, g in _RELATED_INDEX.items() if _near(w, k)))
    return found - {w}


def _same_stem(a: str, b: str) -> bool:
    """One word starts with the other, four letters or more ("deleted",
    "delete"): _near without the spelling test, which is too slow to run
    against every related word of every row."""
    return min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a))


# Request words that ask about money. A row that shows an amount ("£23.21")
# has no words to match them, so over the budget it went first: seen live on
# books.toscrape, "which Travel book is the cheapest" lost every price row and
# the model scrolled and zoomed for 13 turns to read them off the screen.
MONEY_WORDS = frozenset(
    {"price", "prices", "priced", "cheap", "cheaper", "cheapest", "cost", "costs", "expensive", "fare", "fares"}
)
_AMOUNT = re.compile(r"[$£€¥₹]\s?\d|\d\s?(?:usd|eur|gbp|us dollars|dollars|euros|pounds)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Request:
    """What the rows are scored against."""

    words: frozenset[str]
    phrases: tuple[str, ...]  # quoted text in the task, folded
    # Per request word, its related words (RELATED_GROUPS); words with none
    # are left out.
    related: tuple[tuple[str, frozenset[str]], ...] = ()
    # `related` as a dict, built once instead of for every row scored.
    _related: dict[str, frozenset[str]] = field(default_factory=dict, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_related", dict(self.related))

    @classmethod
    def of(cls, *texts: str) -> Request:
        ws: set[str] = set()
        phrases: list[str] = []
        for t in texts:
            if not t:
                continue
            ws |= words(t)
            phrases += [fold(p).strip() for p in _QUOTED.findall(t) if p.strip()]
        rel = tuple((w, r) for w in sorted(ws) if (r := related_words(w)))
        return cls(frozenset(ws), tuple(phrases), rel)


def row_text(el: dict) -> str:
    names = element_names(el)
    value = el.get("value") or ""
    return " ".join([*names, value] if value and value not in names else names)


def score(el: dict, req: Request, pairs: dict[tuple[str, str], int] | None = None) -> float:
    """3 per task word the row's names or value carry, 1.5 per near word, 1
    per word with only a related word there ("remove" on Delete), plus 2 when
    the task names the row's kind of control ("button", "field"); 0 with no
    overlap. A disabled row scores half. `pairs`: how the words of this same
    `req` compare with row words, already worked out for other rows of the
    table (rows share words), filled in as it goes."""
    have = words(row_text(el))
    memo = {} if pairs is None else pairs
    s = 0.0
    for w in req.words:
        if w in have:
            s += 3
            continue
        best = 0
        for h in have:
            found = memo.get((w, h))
            if found is None:
                found = memo[(w, h)] = _pair(w, h, req._related.get(w))
            if found > best:
                best = found
                if best == 2:
                    break
        s += (0.0, 1.0, 1.5)[best]
    if req.words & MONEY_WORDS and _AMOUNT.search(row_text(el)):
        s += 3  # an amount answers a question about price as a named word would
    role = element_role(el)
    if role in req.words or any(role in ROLE_WORDS.get(w, ()) for w in req.words):
        s += 2
    if el.get("enabled") is False:
        s /= 2
    return s


def _pair(w: str, h: str, related: frozenset[str] | None) -> int:
    """2 when row word `h` is near request word `w`, else 1 when it is or
    shares a stem with one of `w`'s related words, else 0."""
    if _near(w, h):
        return 2
    if related and (h in related or any(_same_stem(h, x) for x in related)):
        return 1
    return 0


def named_in_task(el: dict, req: Request) -> bool:
    """The task quotes this row's name or value ("click 'Archive'")."""
    if not req.phrases:
        return False
    text = fold(row_text(el))
    return any(p and p in text for p in req.phrases)


def same_element(el: dict, key: tuple[str, str]) -> bool:
    return (str(el.get("role") or ""), element_name(el)) == key


def element_key(el: dict) -> tuple[str, str]:
    """(role, name): how a row is recognised in a newer table, whose numbers
    may differ."""
    return str(el.get("role") or ""), element_name(el)


@dataclass
class Ranked:
    shown: list[int]  # row numbers in prompt order
    dropped: int


def rank(
    elements: dict[int, dict],
    req: Request,
    *,
    budget: int = DEFAULT_BUDGET,
    focus: dict | None = None,
    recent: Iterable[tuple[str, str]] = (),
) -> Ranked:
    """The rows the prompt carries. At or under the budget: every row in the
    client's order. Over it: rows that must stay (the focused element, rows
    in a dialog, rows the task quotes, rows acted on recently), then the best
    scores, at most `budget` in all (the must-stay rows win the budget when
    there are more of them), sorted by score with reading order (top to
    bottom, then left to right) breaking ties."""
    ids = list(elements)
    if budget <= 0 or len(ids) <= budget:
        return Ranked(ids, 0)
    recent = list(recent)
    focus_key = (str(focus.get("role") or ""), element_name(focus)) if focus else None
    order = {n: i for i, n in enumerate(ids)}

    def must(n: int) -> bool:
        el = elements[n]
        return bool(
            (focus_key and same_element(el, focus_key))
            or element_dialog(el)
            or named_in_task(el, req)
            or any(same_element(el, k) for k in recent)
        )

    pairs: dict[tuple[str, str], int] = {}  # for this call only: app words are not kept
    scores = {n: score(elements[n], req, pairs) for n in ids}

    def reading(n: int) -> tuple[float, int, int, int]:
        el = elements[n]
        return (-scores[n], el["y"] // 8, el["x"], order[n])

    kept = sorted((n for n in ids if must(n)), key=reading)[:budget]
    rest = sorted((n for n in ids if n not in set(kept)), key=reading)
    shown = sorted(kept + rest[: budget - len(kept)], key=reading)
    return Ranked(shown, len(ids) - len(shown))


def rank_texts(task: str, notes: Sequence[str] = ()) -> Request:
    """The request text: the task and the newest note (what the planner said
    it was doing last)."""
    return Request.of(task, notes[-1] if notes else "")
