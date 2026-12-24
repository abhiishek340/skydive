"""Before and after pictures of a task's receipt (P-25, upstream #144).

With `receipt_pictures` on (off by default: run logs and history otherwise
keep no screen content), a planned task keeps two small pictures: the screen
before its first action and after its last. The receipt names them by id
(a file name in this folder); nothing else refers to them.

Where: data_dir/receipt-pictures, on this machine only. The folder is 0700
and each picture 0600. A picture is the client's own frame, so never-touch
apps stay blacked out, downscaled to at most MAX_WIDTH pixels wide and
encoded again as a JPEG without metadata. It is written to a temporary file
in the folder, flushed and renamed, so a reader never sees half a picture.

Password fields: a frame that could show one is never kept (`withheld`).
The client reports them per frame (media.frame.meta `secure_rects`), up to
half a second after the frame, so the brain waits SETTLE_S before it judges
a frame and counts a report on any later frame too. The picture is skipped,
never blacked out: the rectangles cover only the shared or frontmost app's
fields, arrive late, can be sent again for the same frame, and leave out
what sits beside a field (a "show password" toggle, an autofill list).
The client reads only the shared app's fields, so only a Private (one-app)
session keeps pictures: a whole-screen session keeps none and its receipt
says why (WHOLE_SCREEN), until every visible window's fields are read.

Retention: run logs are not pruned, so pictures have their own limits
(`receipt_pictures_keep_days`, `receipt_pictures_keep_mb`), applied with the
audit log's rule (policy/audit.prune): whole files, oldest first, never one
written in the last day. Each brain start applies them, pictures on or off.

Nothing here goes to a model or over the network: the client's task.receipt
names the pictures by id only (gateway/session.py; spec ReceiptPictures), so
the Mac app, on this machine, reads the files itself with the same rules:
only an id this module writes, never through a link. No prompt is built from
a receipt.
"""

from __future__ import annotations

import os
import re
import secrets
import stat
import time
from collections.abc import Iterable
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image

from skydive.policy import audit
from skydive.policy.categories import secure_field
from skydive.system.config import PICTURES_FOLDER
from skydive.system.types import Frame

FOLDER = PICTURES_FOLDER
SUFFIX = ".jpg"
MAX_WIDTH = 640
QUALITY = 60
MAX_PIXELS = 16_000_000  # the largest frame a session accepts (gateway/session._jpeg_size)
# How long after a frame its password-field report can still come: the Mac
# client reads them at most every half second, then reads the app's tree.
SETTLE_S = 1.0
WHICH = ("before", "after")
_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{12}-(?:before|after)\.jpg")

PASSWORD = "a password field may be on screen"
UNCHECKED = "the screen was not checked for password fields yet"
NOT_SAVED = "it could not be saved"
# Until password fields in every visible window are read, only a Private
# (one-app) session keeps pictures: the client reads the shared app's fields,
# and a whole-screen frame can show another window's.
WHOLE_SCREEN = (
    "pictures are kept only in Private (one-app) sessions: on the whole screen, "
    "a password field in another window would not be noticed"
)


def folder(data_dir: str | os.PathLike[str]) -> Path:
    return Path(data_dir).expanduser() / FOLDER


def new_stem() -> str:
    """The shared start of one task's two picture ids."""
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(6)}"


# ------------------------------------------------------------- password fields


def withheld(frame: Frame, later: Iterable[Frame] = (), secure_focus: bool = False) -> str | None:
    """Why `frame` must not be kept, or None when it may be.

    - it, or a frame after it (`later`), lists a password field: the client
      reports one up to SETTLE_S after the frame that shows it;
    - keyboard focus is in a password field (`secure_focus`);
    - it came from a client whose media.frame.meta for it has not arrived,
      so nobody has said whether it shows one."""
    if secure_focus:
        return PASSWORD
    if any(f.meta.get("secure_rects") for f in (frame, *later)):
        return PASSWORD
    if "client_ts" in frame.meta and not frame.meta.get("meta_received"):
        return UNCHECKED
    return None


def focus_is_secure(focused: Iterable[dict[str, Any] | None]) -> bool:
    return any(f is not None and secure_field(f) for f in focused)


# ---------------------------------------------------------------------- files


def downscale(jpeg: bytes, max_width: int = MAX_WIDTH) -> bytes:
    """`jpeg` at most `max_width` pixels wide (never enlarged), as a new
    JPEG without metadata. ValueError or OSError for one that is not a JPEG
    or is too large."""
    with Image.open(BytesIO(jpeg), formats=["JPEG"]) as im:
        w, h = im.size
        if w * h > MAX_PIXELS:
            raise ValueError("picture too large")
        if w > max_width:
            im.draft("RGB", (max_width, max(1, h * max_width // w)))  # decode at a smaller scale
        rgb = im.convert("RGB")
    if rgb.width > max_width:
        rgb = rgb.resize((max_width, max(1, round(h * max_width / w))), Image.Resampling.LANCZOS)
    buf = BytesIO()
    rgb.save(buf, "JPEG", quality=QUALITY, optimize=True)
    return buf.getvalue()


def _private_folder(directory: Path) -> None:
    """Create the folder owner-only, and make an existing one owner-only:
    it is SkyDive's own and holds screen pictures."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix" and (os.stat(directory).st_mode & 0o077):
        os.chmod(directory, 0o700)


def write(directory: Path, picture_id: str, data: bytes) -> Path:
    """Write `data` as `picture_id` in `directory`, owner-only and atomic:
    a temporary file, flushed to disk, then renamed. A failure removes the
    temporary file and raises OSError."""
    if not _ID.fullmatch(picture_id):
        raise ValueError("not a picture id")
    _private_folder(directory)
    final = directory / picture_id
    tmp = directory / f".{picture_id}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, final)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return final


def keep(
    directory: str | os.PathLike[str],
    frames: dict[str, bytes],
    *,
    keep_days: int = 0,
    keep_mb: int = 0,
    stem: str | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Downscale and write each of `frames` ({"before": jpeg, ...}), then
    prune the folder. Returns (ids written, why each other one was not).
    Never raises: a picture that cannot be made or written is left out."""
    d = Path(directory)
    stem = stem or new_stem()
    kept: dict[str, str] = {}
    failed: dict[str, str] = {}
    for which, jpeg in frames.items():
        picture_id = f"{stem}-{which}{SUFFIX}"
        try:
            write(d, picture_id, downscale(jpeg))
        except (OSError, ValueError, Image.DecompressionBombError):
            failed[which] = NOT_SAVED
            continue
        kept[which] = picture_id
    if kept and (keep_days > 0 or keep_mb > 0):
        prune(d, keep_days=keep_days, keep_mb=keep_mb)
    return kept, failed


def prune(
    directory: str | os.PathLike[str], *, keep_days: int = 0, keep_mb: int = 0, now: float | None = None
) -> list[Path]:
    """The audit log's retention rule (policy/audit.prune) for pictures:
    whole pictures older than `keep_days`, then the oldest until the folder
    fits `keep_mb` MiB; never one written in the last day; links, folders
    and every file not named like a picture this module writes stay.
    Returns what was removed."""
    return audit.prune(
        Path(directory), keep_days=keep_days, keep_mb=keep_mb, now=now, matches=_ID.fullmatch, what="receipt picture"
    )


def expire(cfg: Any, now: float | None = None) -> list[Path]:
    """Apply the picture limits when a brain starts, whether pictures are
    on or not: turning them off still lets the old ones go."""
    d = folder(cfg.data_dir)
    days, mb = getattr(cfg, "receipt_pictures_keep_days", 0), getattr(cfg, "receipt_pictures_keep_mb", 0)
    if not (days > 0 or mb > 0) or not d.is_dir():
        return []
    return prune(d, keep_days=days, keep_mb=mb, now=now)


# --------------------------------------------------------------------- reading


def path_of(directory: str | os.PathLike[str], picture_id: Any) -> Path | None:
    """The file of `picture_id` in `directory`, or None: an id that is not
    one this module writes (a path, `..`, another name) or a file that is
    missing, a link or not a plain file."""
    if not isinstance(picture_id, str) or not _ID.fullmatch(picture_id):
        return None
    path = Path(directory) / picture_id
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return path if stat.S_ISREG(st.st_mode) else None


def load(directory: str | os.PathLike[str], picture_id: Any) -> bytes | None:
    """The picture's JPEG bytes, or None when it is missing or damaged."""
    path = path_of(directory, picture_id)
    if path is None:
        return None
    try:
        data = path.read_bytes()
        with Image.open(BytesIO(data), formats=["JPEG"]) as im:
            if im.size[0] * im.size[1] > MAX_PIXELS:
                return None
            im.load()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    return data


def status(directory: str | os.PathLike[str], picture_id: Any) -> str:
    """ok, missing or damaged: for a reader that shows the receipt."""
    if path_of(directory, picture_id) is None:
        return "missing"
    return "ok" if load(directory, picture_id) is not None else "damaged"
