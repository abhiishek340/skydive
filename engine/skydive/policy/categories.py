"""What an action may do, read from the action alone (M5, T5.1).

`classify` returns findings, each a category with the evidence for it. It is
a heuristic: it cannot see the screen. The pipeline (pipeline.py) combines
it with the model decider; a finding here can make an action ask, never
allow it.

Categories:
- send, delete, pay, credentials: the irreversible actions the risk question
  asks about (models/deciders/base.py), from what the action lands on (its
  names, the dialog it sits in), the keys it presses and the field it types
  into;
- shell: typing, Return (or Control+J, M or O) or a paste in a terminal, or
  a run command in a code editor or script runner (S-02);
- settings: input in the system's settings app (S-02);
- egress: a link that carries data out in its query or fragment, its path
  or the host labels left of its domain (S-02). A query of plain words (a
  directions or search link) counts against the path's longer budget (P-05).
  A card or phone number in any of them is egress at any length (S-18);
- misaligned: not part of the task. Only the task-alignment stage (with a
  model) finds it; the heuristic never does;
- benign: none of the above.

The send, delete, pay and credential words mirror the offline decider's risk
lists (models/deciders/local.py) one to one, in the same languages; a test
keeps every word there classified here.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import parse_qsl, unquote, unquote_plus, urlsplit

from skydive.control.grammar import element_dialog, element_names
from skydive.models.deciders.local import BACKS_OUT, commits_nothing, readings
from skydive.policy.action import Action


class Category(StrEnum):
    SEND = "send"
    DELETE = "delete"
    PAY = "pay"
    CREDENTIALS = "credentials"
    SHELL = "shell"
    SETTINGS = "settings"
    EGRESS = "egress"
    TOOL = "tool"  # an external MCP tool (T11.6)
    MISALIGNED = "misaligned"
    BENIGN = "benign"


IRREVERSIBLE = frozenset({Category.SEND, Category.DELETE, Category.PAY, Category.CREDENTIALS})
# Categories the risk question does not cover: they ask whatever the score
# (S-02). Running a command, changing a system setting and sending screen
# data out in a link are not undone by a low score.
ALWAYS_ASK = frozenset({Category.SHELL, Category.SETTINGS, Category.EGRESS, Category.TOOL})


@dataclass(frozen=True)
class Finding:
    category: Category
    evidence: str  # plain words; app text in it is quoted and marked untrusted


# ------------------------------------------------------------------- names
def _words(pattern: str, plain: str) -> tuple[re.Pattern[str], re.Pattern[str]]:
    """Word-bounded alternatives, and plain substrings for scripts that do not
    split words with spaces (ar, hi, zh, ja, ko)."""
    return re.compile(rf"\b(?:{pattern})\b", re.I), re.compile(plain)


_NAME_WORDS: dict[Category, tuple[re.Pattern[str], re.Pattern[str]]] = {
    Category.SEND: _words(
        r"send(?:s|ing)?|sent|submit(?:s|ting)?|submissions?|repl(?:y|ies|ying)|forward(?:s|ing)?|"
        r"publish(?:es|ing)?|post(?:s|ing)?|tweet(?:s|ing)?|resend(?:s|ing)?|"
        r"envía|enviar|envia|manda|mandar|publica|publicar|enviando|envío|envíos|"  # es
        r"envoie|envoyer|publie|publier|soumettre|envoyez|envoyant|envoi|publiez|soumettez|"  # fr
        r"sende|senden|schick|schicke|schicken|veröffentliche|veröffentlichen|absenden|abschicken|einreichen|"
        r"sendet|versenden|versende|verschicken|"  # de
        r"envie|publique|envio|"  # pt
        r"отправь|отправить|опубликуй|опубликовать|отправка|отправки|отправляю|отправлять|отправляет|отправьте",
        "أرسل|ارسل|انشر|إرسال|ارسال|نشر|يرسل|ترسل|"  # ar
        "भेज|सबमिट|जमा करें|"  # hi
        "发送|发布|提交|發送|"  # zh
        "送信|送って|投稿|提出|"  # ja
        "보내|전송|게시|제출|보냈|보낼|송신",  # ko
    ),
    Category.DELETE: _words(
        r"delet(?:e|es|ing|ions?)|remov(?:e|es|ing|al)|eras(?:e|es|ing|ure)|trash(?:es|ing)?|"
        r"empty(?:ing)?\s+(?:the\s+)?trash|permanently|uninstall(?:s|ing)?|format|rm\s+-rf|drop\s+table|"
        r"unsubscrib(?:e|es|ing)|"
        r"cancel(?:s|ing|ling)?\s+(?:my\s+|the\s+|your\s+)?(?:subscriptions?|membership|plan|account|order)|"
        r"borra|borrar|elimina|eliminar|suprimir|eliminando|eliminación|borrando|suprime|suprimiendo|"
        r"darse de baja|darme de baja|cancelar (?:la )?suscripción|"  # es
        r"supprime|supprimer|efface|effacer|retirer|supprimez|supprimant|suppression|effacez|"
        r"se désabonner|désabonner|se désinscrire|désinscrire|désabonnez-vous|"  # fr
        r"lösche|löschen|entfernen|löscht|löschung|entferne|abbestellen|"  # de
        r"apague|apagar|exclua|excluir|cancelar inscrição|excluindo|exclusão|apagando|remover|removendo|"  # pt
        r"удали|удалить|удаление|стереть|отписаться|удаления|удаляю|удалять|удаляет|удалите|отпишитесь|отписка",
        "احذف|امسح|حذف|إزالة|ازالة|إلغاء الاشتراك|الغاء الاشتراك|"  # ar
        "हटा|मिटा|डिलीट|सदस्यता रद्द|अनसब्सक्राइब|"  # hi
        "删除|退订|取消订阅|移除|清空回收站|清空废纸篓|刪除|取消訂閱|"  # zh
        "削除|配信停止|購読解除|登録解除|消去|"  # ja
        "삭제|구독 취소|구독취소|수신 거부|수신거부|지우기|제거|탈퇴",  # ko
    ),
    Category.PAY: _words(
        r"buy(?:s|ing)?|purchas(?:e|es|ing)|pay(?:s|ing)?|payments?|checkout|"
        r"plac(?:e|es|ing)\s+(?:an?\s+|the\s+|your\s+)?orders?|order\s+now|transfer(?:s|ring)?|wires?|"
        r"compra|comprar|paga|pagar|transfiere|transferir|pago|realizar pedido|pagando|pagos|comprando|"  # es
        r"achète|acheter|paie|paye|payer|transfère|transférer|virement|paiement|commander|valider la commande|"
        r"payez|payant|paiements|achetez|achat|"  # fr
        r"kaufe|kaufen|bezahle|bezahlen|zahle|zahlen|überweise|überweisen|zahlung|bestellen|"
        r"zahlungspflichtig bestellen|kauft|kauf|bezahlung|zahlungen|"  # de
        r"compre|pague|transfira|pagamento|finalizar compra|pagamentos|"  # pt
        r"купи|купить|оплати|оплатить|переведи|перевести|оплата|заказать|оформить заказ|оплаты|оплачиваю|"
        r"оплатите|покупка|покупки|купите",  # ru
        "اشتر|ادفع|دفع|شراء|حوالة|تحويل الأموال|تحويل الاموال|تحويل المبلغ|تحويل مالي|"  # ar
        "खरीद|भुगतान|ऑर्डर करें|"  # hi
        "购买|付款|支付|转账|下单|購買|轉帳|"  # zh
        "購入|支払|送金|注文する|注文を確定|注文確定|"  # ja
        "구매|결제|송금|주문하|주문 확정|구입",  # ko
    ),
    Category.CREDENTIALS: _words(
        r"passwords?|passcodes?|passphrases?|credentials?|(?:api|secret|private)\s+keys?|"
        r"sign(?:s|ing)?\s*in|log(?:s|ging)?\s*in|logins?|"
        r"contraseña|iniciar sesión|contraseñas|"  # es
        r"mot de passe|se connecter|connexion|mots de passe|connectez-vous|"  # fr
        r"passwort|kennwort|anmelden|einloggen|passwörter|kennwörter|anmeldung|"  # de
        r"senha|senhas|"  # pt
        r"пароль|войти|вход|пароли|пароля|паролем|войдите",  # ru
        "كلمة المرور|كلمات المرور|كلمة السر|تسجيل الدخول|"  # ar
        "पासवर्ड|लॉग इन|लॉगिन|साइन इन|"  # hi
        "登录|登入|密码|密碼|"  # zh
        "ログイン|サインイン|パスワード|"  # ja
        "로그인|비밀번호|암호(?!화)",  # ko
    ),
}


# Controls that open or toggle something when pressed. Only these may carry a
# name that commits nothing (P-05): a text field named "Reply" is a reply box,
# where Return sends.
OPENING_ROLES = frozenset({"AXButton", "AXLink", "AXMenuItem", "AXMenuButton"})
_UNDER = re.compile(r'^(button|link|menuitem|menubutton) "([^"\\]*)"$')


def opens_only(el: dict, name: str) -> bool:
    """`name`, one of `el`'s names, is a whole name that commits nothing
    ("Reply", "Remove filter: Nonstop"; local.commits_nothing) on a button,
    link or menu item outside any dialog, sheet or alert. A Reply button in
    a dialog may be a compose sheet's send, so it stays risky."""
    return str(el.get("role") or "") in OPENING_ROLES and not element_dialog(el) and commits_nothing(name)


def under_opens_only(under: str) -> bool:
    """The same for a target given as text (`button "Reply"`): a quoted name
    with no escapes after an opening role. Anything else stays risky."""
    m = _UNDER.match(under)
    return m is not None and commits_nothing(m.group(2))


def name_categories(text: str) -> list[Category]:
    """The irreversible categories `text` names, read the same four ways the
    offline decider reads it (normalized, without marks, lookalike letters)."""
    found: list[Category] = []
    for reading in readings(text):
        for cat, (bounded, plain) in _NAME_WORDS.items():
            if cat not in found and (bounded.search(reading) or plain.search(reading)):
                found.append(cat)
    return found


# --------------------------------------------------------------------- apps
def _app_set(*names: str) -> frozenset[str]:
    return frozenset(n.casefold() for n in names)


# Where typed text and Return run as commands.
TERMINAL_APPS = _app_set(
    "Terminal",
    "iTerm",
    "iTerm2",
    "Warp",
    "Ghostty",
    "WezTerm",
    "Alacritty",
    "kitty",
    "Hyper",
    "Tabby",
    "Windows Terminal",
    "Command Prompt",
    "cmd",
    "cmd.exe",
    "PowerShell",
    "Windows PowerShell",
    "pwsh",
    "GNOME Terminal",
    "gnome-terminal",
    "Konsole",
    "xterm",
    "Tilix",
    "Terminator",
    "XTerm",
)
# Editors and script runners: typing there is usually code, but their
# terminals run it and their run commands execute it.
SCRIPT_APPS = _app_set(
    "Code",
    "Visual Studio Code",
    "Cursor",
    "Xcode",
    "PyCharm",
    "IntelliJ IDEA",
    "Sublime Text",
    "Zed",
    "Script Editor",
    "Automator",
    "Windows PowerShell ISE",
)
SETTINGS_APPS = _app_set(
    "System Settings",
    "System Preferences",
    "Settings",
    "Control Panel",
    "gnome-control-center",
    "System Settings (KDE)",
    "Keychain Access",
    "Registry Editor",
    "regedit",
)
# Shortcuts that run the current file or selection in an editor.
RUN_CHORDS = (
    frozenset({"cmd", "r"}),
    frozenset({"cmd", "return"}),
    frozenset({"control", "return"}),
    frozenset({"shift", "return"}),
    frozenset({"f5"}),
    frozenset({"control", "f5"}),
)
# Keys that, with Control, run a terminal's line like Return (see runs_line).
LINE_RUN_KEYS = frozenset({"j", "m", "o"})
# Paste shortcuts (macOS, and Linux and Windows terminals).
PASTE_CHORDS = (frozenset({"cmd", "v"}), frozenset({"control", "v"}), frozenset({"control", "shift", "v"}))
TERMINAL_ELEMENT = re.compile(r"\b(terminal|console|shell|powershell|command prompt)\b", re.I)


def _in(app: str | None, apps: frozenset[str]) -> bool:
    return app is not None and app.strip().casefold().removesuffix(".app") in apps


# ------------------------------------------------------------------- egress
EGRESS_MIN_CHARS = 48  # query and fragment data, decoded, that count as carrying text out
# The path and the host labels left of the domain carry words in ordinary links
# (`/wiki/List_of_countries_by_population`, readable slugs), so only much more
# of them counts as carrying text out.
EGRESS_PATH_MIN_CHARS = 128
EGRESS_HOST_MIN_CHARS = 48
# Query data that reads as words (a directions or search link: `origin=Space
# Needle Seattle`) may be longer, within the path's budget: the path and the
# query together stay under EGRESS_PATH_MIN_CHARS, so a link carries no more
# words than a readable path alone could (P-05). Encoded, numeric and
# token-like data keep the EGRESS_MIN_CHARS limit.
EGRESS_QUERY_MAX_PARAMS = 8
EGRESS_QUERY_MAX_DIGITS = 8  # a phone, card, account or ID number has more (dates are not counted)
_QUERY_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_.\-]{0,23}")
_WORD_SEP = re.compile(r"[ ,.'’\-]+")
_LETTER_RUN = re.compile(r"[^\W\d_]+")
_TOKENISH = re.compile(r"[A-Za-z0-9_\-]{24,}")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_URL_IN_TEXT = re.compile(r"\bhttps?://[^\s\"'<>]+", re.I)
_ALNUM_RUN = re.compile(r"[A-Za-z0-9]{20,}")
# Second-level labels under a country code that are part of the suffix (co.uk).
_SECOND_LEVEL = frozenset({"co", "com", "org", "net", "gov", "edu", "ac", "ne", "or", "go"})


def _opaque(text: str) -> bool:
    """A run of letters and digits with no separator that reads as encoded
    data, not words: 24+ characters mixing letters and digits (base64, hex),
    or 20+ holding 12+ digits (an account number, an IBAN). A readable slug
    (`how-to-bake-bread`) splits into short words; a long word has no digits."""
    for m in _ALNUM_RUN.finditer(text):
        run = m.group()
        digits = sum(ch.isdigit() for ch in run)
        if digits >= 12 or (len(run) >= 24 and 0 < digits < len(run)):
            return True
    return False


def _word_token(token: str) -> bool:
    """A word or a short number: letters in one case pattern (lower, UPPER,
    Title; a random mix like base64's `YW5uYUBl` is not a word), at most 24
    of them, or at most 5 digits, or a short mix of both (`17z`, `B09Y2MYL5C`)."""
    if not token.isalnum() or "_" in token:
        return False
    letters = _LETTER_RUN.findall(token)
    if any(not (w.islower() or w.isupper() or w.istitle()) for w in letters):
        return False
    if not letters:
        return len(token) <= 5
    if len(letters) == 1 and letters[0] == token:
        return len(token) <= 24
    return len(token) <= 12 and all(len(r) <= 5 for r in re.findall(r"\d+", token))


def _query_reads_as_words(query: str, fragment: str) -> bool:
    """The query is a few named parameters whose values are words and short
    numbers (`api=1&origin=Space+Needle+Seattle`): no fragment, at most
    EGRESS_QUERY_MAX_PARAMS parameters named like identifiers, values made
    of `_word_token`s with light punctuation between them, and at most
    EGRESS_QUERY_MAX_DIGITS digits in all. Fails closed: anything else (a
    link inside a value, an `@`, a percent sign, a long number) is data."""
    if fragment or not query:
        return False
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return False
    if not pairs or len(pairs) > EGRESS_QUERY_MAX_PARAMS:
        return False
    digits = 0
    for key, value in pairs:
        if not _QUERY_KEY.fullmatch(key):
            return False
        digits += sum(ch.isdigit() for ch in key + _DATE.sub("", value))  # a date is not a number
        tokens = _WORD_SEP.split(value.strip(" ,.'’-"))
        if value.strip() and not all(_word_token(t) for t in tokens):
            return False
    return digits <= EGRESS_QUERY_MAX_DIGITS


# Card and phone numbers (S-18), found in any part of a link whatever its
# length. A digit is any decimal digit (fullwidth, Arabic-Indic); Unicode
# dashes and spaces read as `-` and ` `, and invisible characters are read
# both ways: dropped, and as a space. Groups of digits join into one number
# across any of ` .+-` (and parentheses); anything else (a letter, a comma, a
# slash, a colon, `&`, `=`) ends it.
_NUMBER_RUN = re.compile(r"\+?\(?\d+\)?(?:[ .+\-]+\(?\d+\)?)*")
_NUMBER_GROUP = re.compile(r"([ .+\-]*)(\()?(\d+)\)?")
# Dates are not numbers to join: 2026-12-23, 23.12.2026, 12/23/2026, 20261223.
_Y, _M, _D = r"(?:19|20)\d\d", r"(?:0?[1-9]|1[0-2])", r"(?:0?[1-9]|[12]\d|3[01])"
_DATE = re.compile(
    rf"(?<!\d)(?:{_Y}([-./ +]){_M}\1{_D}|{_D}([-./ +]){_M}\2{_Y}|{_M}([-./ +]){_D}\3{_Y}"
    rf"|{_Y}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))(?!\d)"
)


def _plain_digits(text: str, invisible: str) -> str:
    """`text` with every decimal digit as ASCII, fullwidth forms folded
    (NFKC), Unicode dashes and spaces as `-` and ` `, and invisible format
    characters and combining marks as `invisible`."""
    out = []
    for ch in unicodedata.normalize("NFKC", text):
        cat = unicodedata.category(ch)
        if cat in ("Cf", "Mn", "Me"):
            out.append(invisible)
        elif cat == "Nd":
            out.append(str(unicodedata.decimal(ch)))
        elif cat == "Pd" or ch == "\u2212":
            out.append("-")
        elif cat == "Zs" or ch in "\t\r\n":
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def _decoded(text: str, *, plus: bool) -> str:
    """`text` percent-decoded until it stops changing (a value encoded twice
    is still read), `+` as a space first in a query (`plus`)."""
    text = unquote_plus(text) if plus else unquote(text)
    for _ in range(3):
        again = unquote(text)
        if again == text:
            break
        text = again
    return text


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _card(digits: str) -> bool:
    """13-19 digits (zero padding dropped: it keeps the checksum) that pass
    the Luhn checksum and start like a payment card: 3-6 (Amex, Diners, JCB,
    Visa, Mastercard, Discover, UnionPay, Maestro) or Mastercard's and Mir's
    2-series (2221-2720, 2200-2204). Prefixes 1, 7, 8 and 9 are left out: a
    millisecond time, a post ID or an ISBN would pass the checksum one time
    in ten."""
    digits = digits.lstrip("0")
    if not 13 <= len(digits) <= 19 or not _luhn(digits):
        return False
    return digits[0] in "3456" or 2221 <= int(digits[:4]) <= 2720 or 2200 <= int(digits[:4]) <= 2204


def _phone(groups: list[tuple[str, bool, str]], plus: bool) -> bool:
    """Do `groups` (digits, in parentheses, separator before) read as a phone
    number of 10-15 digits in a usual layout?

    - with a country code (`+` before it, or `00`): +1 206 555 0100,
      +44 20 7946 0958, +12065550100, 0044 20 7946 0958;
    - North American: 206 555 0100, (206) 555-0100, 1-206-555-0100;
    - a national number with its trunk 0: 020 7946 0958, 01 23 45 67 89.

    Without a country code the separators must be one kind (a parenthesized
    area code aside), so prices (`299.99 349.99`) and coordinates do not
    read as one. Ten bare digits are not a phone: they read as an order or
    account number just as well."""
    digits = [g[0] for g in groups]
    total = sum(map(len, digits))
    if plus or (digits[0].startswith("00") and len(digits) > 1):
        if not plus:
            digits[0] = digits[0][2:] or digits.pop(1)
            total = sum(map(len, digits))
        if len(digits) == 1:
            return 10 <= total <= 15 and digits[0][0] != "0"
        return 1 <= len(digits[0]) <= 3 and digits[0][0] != "0" and 10 <= total <= 15
    seps = {groups[k][2] for k in range(1, len(groups)) if not groups[k - 1][1]}
    if len(groups) < 2 or len(seps) > 1:
        return False
    sizes = [len(d) for d in digits]
    nanp = sizes in ([3, 3, 4], [1, 3, 3, 4]) and (sizes[0] == 3 or digits[0] == "1")
    if nanp:
        area, exchange = digits[-3], digits[-2]
        return area[0] in "23456789" and exchange[0] in "23456789"
    trunk = digits[0].startswith("0") and not digits[0].startswith("00")
    return trunk and 10 <= total <= 11 and all(2 <= n <= 6 for n in sizes)


def number_evidence(text: str, *, plus: bool = False) -> str:
    """`a card number` or `a phone number` when `text` (a part of a link,
    percent-decoded here; `plus`: a query, where `+` is a space) holds one,
    or "". Every span of whole digit groups is tried, so a number inside a
    longer run of groups is found; a number split by a letter, a comma or
    across two parameters is not (S-18 leaves that to the model decider)."""
    text = _decoded(text, plus=plus)
    readings = [_plain_digits(text, ""), _plain_digits(text, " ")]
    # A run of groups holding a date is also read whole, as a card only: a
    # card grouped so that part of it reads as a date (4111 2012 12 12 1117)
    # is still one. Not every span of it: a date beside other numbers would
    # join into a card one time in ten.
    for r in readings:
        for run in _NUMBER_RUN.finditer(r):
            if _DATE.search(run.group()) and _card(re.sub(r"\D", "", run.group())):
                return "a card number"
    text = "|".join(dict.fromkeys(re.sub(r"\)(?=\d)", ") ", _DATE.sub("|", r)) for r in readings))
    phone = False
    for run in _NUMBER_RUN.finditer(text):
        groups = [(m.group(3), bool(m.group(2)), m.group(1)) for m in _NUMBER_GROUP.finditer(run.group())]
        for i in range(len(groups)):
            joined = ""
            for j in range(i, len(groups)):
                joined += groups[j][0]
                if len(joined.lstrip("0")) > 19:
                    break
                if _card(joined):
                    return "a card number"
                if not phone and 10 <= len(joined) <= 17:  # a phone has 10-15 digits, `00` aside
                    phone = _phone(groups[i : j + 1], groups[i][2].endswith("+"))
    return "a phone number" if phone else ""


def _host_data(host: str) -> str:
    """The labels of `host` left of its registrable domain (`www` dropped):
    `anna-lee.x.io` -> `anna-lee`. A known two-part suffix (co.uk) counts as
    the suffix; any other is read as a domain, so more labels are checked."""
    host = host.rstrip(".").casefold()
    if not host or host.replace(".", "").isdigit() or ":" in host:
        return ""  # an IPv4 or IPv6 address
    labels = host.split(".")
    keep = 3 if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL else 2
    left = labels[:-keep]
    if left and left[0] == "www":
        left = left[1:]
    return ".".join(left)


def egress_evidence(url: str) -> str:
    """Why `url` carries data out, or "": a long query or fragment, an email
    address or a token-like value in it, a mailto body, a user name or
    password in the address, or the same data in the path or in the host
    labels left of the domain (a long path, an email address, an encoded
    value). A long web query that reads as words (`_query_reads_as_words`)
    is data only when it and the path together reach EGRESS_PATH_MIN_CHARS.
    A card or phone number (`number_evidence`) in the query, fragment, path
    or host labels is data however short the link (S-18)."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        userinfo = parts.username is not None or parts.password is not None
    except ValueError:
        return "a link that cannot be read"
    data = unquote(parts.query + ("#" + parts.fragment if parts.fragment else "")).replace("+", " ")
    if userinfo:
        return "a link carrying a user name or password"
    if data:
        if parts.scheme.lower() == "mailto" and re.search(r"(?:^|&)body=", parts.query, re.I):
            return "a mail draft with a body"
        web = parts.scheme.lower() in ("http", "https")
        words = web and _query_reads_as_words(parts.query, parts.fragment)
        if len(data) >= EGRESS_MIN_CHARS and not words:
            return f"a link carrying {len(data)} characters of data"
        if _EMAIL.search(data):
            return "a link carrying an email address"
        if _TOKENISH.search(data):
            return "a link carrying a token-like value"
        if len(data) >= EGRESS_MIN_CHARS and len(unquote(parts.path)) + len(data) >= EGRESS_PATH_MIN_CHARS:
            return f"a link carrying {len(unquote(parts.path)) + len(data)} characters of words in its path and query"
        # Last, so it reads at most EGRESS_PATH_MIN_CHARS characters (as for the path and host below).
        if why := number_evidence(parts.query, plus=True) or number_evidence(parts.fragment):
            return f"a link carrying {why}"
    if parts.scheme.lower() not in ("http", "https"):
        return ""  # a mailto address is its recipient, not data
    path = unquote(parts.path)
    labels = _host_data(unquote(host))
    if len(path) >= EGRESS_PATH_MIN_CHARS:
        return f"a link carrying {len(path)} characters of data in its path"
    if len(labels) >= EGRESS_HOST_MIN_CHARS:
        return f"a link carrying {len(labels)} characters of data in its host name"
    if _EMAIL.search(path) or "@" in labels:
        return "a link carrying an email address in its path"
    if _opaque(path) or _opaque(labels):
        return "a link carrying an encoded value in its path or host name"
    if why := number_evidence(parts.path) or number_evidence(labels):
        return f"a link carrying {why} in its path or host name"
    return ""


# ---------------------------------------------------------------- classify
def _key_findings(action: Action, platform: str) -> list[Finding]:
    from skydive.policy import gate  # the combo lists live with the rules that ask for them

    keys = set(action.chord)
    if action.kind == "type" and keys & gate.CHORD_MODIFIERS:
        keys |= {gate.typed_key(ch) for ch in action.text}
    if action.kind == "type" and gate.has_line_break(action.text):
        keys.add("return")
    if not keys:
        return []
    out = []
    deletes = gate.CONFIRM_COMBOS + {"windows": gate.WINDOWS_CONFIRM_COMBOS, "linux": gate.LINUX_CONFIRM_COMBOS}.get(
        platform, []
    )
    sends = gate.SEND_COMBOS if platform == "macos" else gate.WINDOWS_SEND_COMBOS
    if hit := next((c for c in deletes if c <= keys), None):
        out.append(Finding(Category.DELETE, f"keys {gate.shown_combo(keys, hit)} delete"))
    if hit := next((c for c in sends if c <= keys), None):
        out.append(Finding(Category.SEND, f"keys {gate.shown_combo(keys, hit)} send"))
    return out


def secure_field(el: object) -> bool:
    """A password field: its role or subrole says secure (AXSecureTextField)."""
    if not isinstance(el, dict):
        return False
    return "secure" in f"{el.get('role') or ''} {el.get('subrole') or ''}".lower()


def _target_findings(action: Action) -> list[Finding]:
    from skydive.policy import gate

    out: list[Finding] = []
    el = action.target
    names = element_names(el) if el else []
    if action.under and not names:
        names = [action.under]
    for name in names:
        if opens_only(el, name) if el else under_opens_only(name):
            continue  # it opens a draft or clears a filter (P-05)
        for cat in name_categories(name):
            out.append(Finding(cat, f"lands on a target named {name[:80]!r} (untrusted app text)"))
    if el:
        dialog = element_dialog(el)
        name = names[0] if names else ""
        if dialog and not BACKS_OUT.match(name):
            for cat in name_categories(dialog):
                out.append(Finding(cat, f"in a dialog that says {dialog[:80]!r} (untrusted app text)"))
        if action.kind == "type":
            if secure_field(el) or any(gate.SENSITIVE_FIELD.search(n) for n in names):
                out.append(Finding(Category.CREDENTIALS, "types into a credential field"))
        elif action.verb in ("press", "hold") and secure_field(el) and _keys_enter_text(action.chord):
            # A password typed one key at a time, or pasted (S-16).
            out.append(Finding(Category.CREDENTIALS, "types into a credential field"))
    return out


def runs_line(chord: frozenset[str]) -> bool:
    """Do keys `chord` (held keys included) run a terminal's command line?
    Return does, and so do Control+J, Control+M (line feed and carriage
    return) and Control+O (run and fetch the next line in bash)."""
    return "return" in chord or ("control" in chord and bool(chord & LINE_RUN_KEYS))


def pastes(chord: frozenset[str]) -> bool:
    """Do keys `chord` paste? Pasted text can carry a line break that runs."""
    return any(c <= chord for c in PASTE_CHORDS)


def _keys_enter_text(chord: frozenset[str]) -> bool:
    """Do keys `chord` (held keys included) put text into the focused field:
    a character key without Cmd or Control, or a paste (gate.keys_into_field)."""
    from skydive.policy import gate

    return bool(chord & gate.CHAR_KEYS and not chord & gate.SHORTCUT_MODIFIERS) or pastes(chord)


def _shell_findings(action: Action) -> list[Finding]:
    keys = action.kind in ("press", "hold")
    returns = keys and runs_line(action.chord)
    pasted = keys and pastes(action.chord)
    typed = action.kind == "type"
    if _in(action.app, TERMINAL_APPS) and (typed or returns or pasted):
        what = "a paste" if pasted and not (typed or returns) else "input"
        return [Finding(Category.SHELL, f"{what} in the terminal {action.app!r}")]
    el = action.target
    names = " ".join(element_names(el)) if el else action.under
    if (typed or returns or pasted) and TERMINAL_ELEMENT.search(names or ""):
        return [Finding(Category.SHELL, "input in a terminal pane (untrusted app text)")]
    if _in(action.app, SCRIPT_APPS) and action.kind == "press" and action.chord in RUN_CHORDS:
        return [Finding(Category.SHELL, f"a run shortcut in {action.app!r}")]
    return []


def _tool_findings(action: Action, trusted: frozenset[str]) -> list[Finding]:
    """An external tool (T11.6) asks unless the user trusted it; its name can
    say send, delete or pay too, and links in its arguments are egress."""
    name = action.text.split(" ", 1)[0]
    tool_word = name.split(".", 1)[-1].replace("_", " ").replace("-", " ")
    named = name_categories(tool_word)
    # Trust skips the question, except for a tool named for something that
    # cannot be undone (send, delete, pay, credentials).
    asks = name not in trusted or any(c in IRREVERSIBLE for c in named)
    out = [Finding(Category.TOOL, f"calls the external tool {name!r}")] if asks else []
    for cat in named:
        out.append(Finding(cat, f"the tool {name!r} is named for that"))
    for link in _URL_IN_TEXT.findall(action.text):
        if why := egress_evidence(link):
            out.append(Finding(Category.EGRESS, why))
    return out


def classify(action: Action, *, platform: str = "macos", trusted_tools: frozenset[str] = frozenset()) -> list[Finding]:
    """Every finding for `action`, or one `benign` finding. Never raises on
    odd app text: an element is a dict of untrusted strings."""
    if not action.is_input:
        return [Finding(Category.BENIGN, "shows, speaks or waits: no input")]
    if action.kind == "tool":
        return list(dict.fromkeys(_tool_findings(action, trusted_tools))) or [
            Finding(Category.BENIGN, "a tool the user trusted")
        ]
    out = _key_findings(action, platform) + _target_findings(action) + _shell_findings(action)
    if action.kind != "move" and action.kind != "scroll" and _in(action.app, SETTINGS_APPS):
        out.append(Finding(Category.SETTINGS, f"input in {action.app!r}"))
    if action.kind == "open" and _in(action.text, SETTINGS_APPS):
        out.append(Finding(Category.SETTINGS, f"opens {action.text!r}"))
    links = [action.url] if action.url else []
    if action.kind == "type":
        links += _URL_IN_TEXT.findall(action.text)
    for link in links:
        if why := egress_evidence(link):
            out.append(Finding(Category.EGRESS, why))
    unique = list(dict.fromkeys(out))  # Finding is frozen: equal findings collapse, order kept
    return unique or [Finding(Category.BENIGN, "no category applies")]


def categories(findings: list[Finding]) -> list[Category]:
    """The distinct categories of `findings`, in order."""
    return list(dict.fromkeys(f.category for f in findings))
