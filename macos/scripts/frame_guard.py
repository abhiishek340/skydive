"""Refuse to continue an E2E run when the brain's newest frame shows more
than the target app. Needs PYTHONPATH=engine (Pillow); SKYDIVE_PORT picks the brain.

    python macos/scripts/frame_guard.py "X Y" "X Y W H" ...   # element centers or rects (frame px) inside the app
"""

import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from brain_ctl import call

from skydive.policy.privacy import box_around, check


def main(argv):
    rects = []
    for a in argv:
        v = [int(n) for n in a.split()]
        if len(v) not in (2, 4):
            print(__doc__)
            return 2
        rects.append((v[0], v[1], 1, 1) if len(v) == 2 else (v[0], v[1], v[2], v[3]))
    if not rects:
        print(__doc__)
        return 2
    out = call("observe")
    if "error" in out or "value" not in out:
        print(f"frame_guard: no frame ({out})")
        return 1
    box = box_around(rects, 140, 160)
    try:
        check(base64.b64decode(out["value"]["jpeg"]), box)
    except RuntimeError as exc:
        print(f"frame_guard: {exc}")
        return 1
    print("frame_guard: frame shows only the target app")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
