"""What happens to a typed or spoken request: the instant path, the handoff
of a failed open to the model, and how the task ends in each mode.

Fake planners only: no key, no network, no real input."""

import pytest

from skydive.control import quick_commands as instant
from skydive.control.grammar import Command, parse_line

# ------------------------------------------------------------------ grammar
# Each phrasing and the one line it runs (macOS keys, pointer at 10,10 on a
# 1280 x 800 frame), or None: it goes to the model. A phrasing must never run
# a wrong action; when in doubt it goes to the model.
OPEN = [
    ("open Chrome", 'open "Chrome"'),
    ("Open Chrome.", 'open "Chrome"'),
    ("Open Chrome!", 'open "Chrome"'),
    ("open chrome please", 'open "chrome"'),
    ("Please open Chrome", 'open "Chrome"'),
    ("Could you open Chrome please", 'open "Chrome"'),
    ("can you open chorme", 'open "chorme"'),  # the app finds no such name: the model reads the typo
    # A request put as a question: its one final "?" is punctuation.
    ("Can you open Chrome?", 'open "Chrome"'),
    ("can you open chorme?", 'open "chorme"'),
    ("Could you open Google Chrome?", 'open "Google Chrome"'),
    ("Would you open the Photos app?", 'open "Photos"'),
    ("Will you open Safari?", 'open "Safari"'),
    ("Can you open Safari, please?", 'open "Safari"'),
    ("can you please open Safari?", 'open "Safari"'),
    ("Hey SkyDive, can you open Safari?", 'open "Safari"'),
    ("Can you open Chrome for me?", 'open "Chrome"'),
    ("Can you open google.com?", 'open "https://google.com"'),
    ("please open chrome for me", 'open "chrome"'),
    ("open chrome for me", 'open "chrome"'),
    ("open chrome for me, please", 'open "chrome"'),
    ("Open Google Chrome", 'open "Google Chrome"'),
    ("open the Chrome app", 'open "Chrome"'),
    ("open the google chrome app", 'open "google chrome"'),
    ("open Visual Studio Code", 'open "Visual Studio Code"'),
    ('open "Visual Studio Code"', 'open "Visual Studio Code"'),
    ("open 'Downloads'", 'open "Downloads"'),
    ("open the Downloads folder", 'open "Downloads"'),
    ("open Notes application", 'open "Notes"'),
    ("Hey SkyDive, open Safari", 'open "Safari"'),
    ("open App Store", 'open "App Store"'),
    ("open 1Password", 'open "1Password"'),
    ("open google.com", 'open "https://google.com"'),
    # To the model: questions without a request, tasks, and loose names.
    ("Open Chrome?", None),  # no "can you": maybe a question about the app
    ("Can you open Chrome??", None),
    ("please, can you open Safari?", None),
    ("can you open it?", None),
    ("open the app", None),
    ("open a file", None),
    ("open it", None),
    ("open, Safari", None),
    ("open Terminal and run ls", None),
    ("can you open Safari and Chrome?", None),
    ("can you open the settings and turn on dark mode?", None),
    ("Can you open settings to wifi?", None),
    ("open 'my folder'", None),  # quoted, but "my folder" reads like a task
    ("launch Safari", None),
    ("abre Safari", None),
]
SCROLL = [
    ("scroll down", "scroll 10 10 0 360"),
    ("Scroll down.", "scroll 10 10 0 360"),
    ("Scroll down!", "scroll 10 10 0 360"),
    ("can you scroll down?", "scroll 10 10 0 360"),
    ("Can you scroll down please", "scroll 10 10 0 360"),
    ("please scroll down for me", "scroll 10 10 0 360"),
    ("scroll down, please.", "scroll 10 10 0 360"),
    ("scroll down a little", "scroll 10 10 0 120"),
    ("scroll up a lot", "scroll 10 10 0 -960"),
    ("would you scroll up 3?", "scroll 10 10 0 -360"),
    ("scroll up 30", "scroll 10 10 0 -3600"),
    ("Could you scroll down a page?", "scroll 10 10 0 680"),
    ("move down a page", "scroll 10 10 0 680"),
    ("page down please", "scroll 10 10 0 680"),
    ("scroll down 10 pages", "scroll 10 10 0 6800"),
    ("Scroll down?", None),
    ("scroll down 0", None),
    ("scroll down 31", None),
    ("can you scroll down 999?", None),
    ("scroll down 11 pages", None),
    ("scroll to the bottom", None),
    ("scroll left", None),
    ("go down", None),
]
KEYS = [
    ("next tab", "press control+tab"),
    ("Next tab, please", "press control+tab"),
    ("switch to the next tab", "press control+tab"),
    ("Can you go to the next tab?", "press control+tab"),
    ("previous tab", "press control+shift+tab"),
    ("prev tab", "press control+shift+tab"),
    ("new tab", "press cmd+t"),
    ("can you open new tab?", "press cmd+t"),
    ("zoom in please", "press cmd+="),
    ("zoom out", "press cmd+-"),
    ("press enter", "press return"),
    ("Press the enter key", "press return"),
    ("Can you press enter?", "press return"),
    ("please press enter", "press return"),
    ("press command shift t", "press cmd+shift+t"),
    ("press esc", "press escape"),
    ("go back please", "press cmd+["),
    ("Can you go back?", "press cmd+["),
    ("refresh the page", "press cmd+r"),
    ("¡recarga!", "press cmd+r"),
    ("nueva pestaña", "press cmd+t"),
    ("last tab", None),
    ("close this tab", None),
    ("next tab?", None),
    ("zoom in a bit", None),
    ("press the space bar", None),
    ("press enter twice", None),
    ("hit enter", None),
    ("press cmd+a then delete", None),
    ("forward", None),
    ("¿Puedes volver atrás?", None),
]
CLICK_TYPE_UNDO = [
    ("click", "click 10 10"),
    ("Click.", "click 10 10"),
    ("click there please", "click 10 10"),
    ("can you click?", "click 10 10"),
    ("double-click", "double 10 10"),
    ("right click", "click 10 10 right"),
    ("click the button", None),
    ("click on it", None),
    ("left click", None),
    ("triple click", None),
    ("type hello", 'type "hello"'),
    ("please type hello", 'type "hello"'),
    ("type 'don't tell: x'", 'type "don\'t tell: x"'),
    ("type don't tell", 'type "don\'t tell"'),
    ('Can you type "hello?"', 'type "hello?"'),
    ("type ‘single’", 'type "single"'),  # curly quotes are quotes, not text
    ("type ‘don’t tell: x’", 'type "don\'t tell: x"'),
    ("type hello?", None),
    ("can you type hello?", None),  # the "?" may be part of the text
    ("can you type 'hello'?", None),
    ("type hello for me", None),
    ("type hello, world", None),
    ("type a reply to Anna", None),
    ("undo", "press cmd+z"),
    ("undo that, please", "press cmd+z"),
    ("could you undo that?", "press cmd+z"),
    ("take that back", "press cmd+z"),
    ("deshacer eso", "press cmd+z"),
    ("undo everything", None),
    ("redo", None),
]


@pytest.mark.parametrize("text, line", OPEN + SCROLL + KEYS + CLICK_TYPE_UNDO)
def test_each_phrasing_runs_its_one_line_or_goes_to_the_model(text, line):
    intent = instant.match(text, platform="macos")
    if line is None:
        assert intent is None, intent
        return
    assert intent is not None, text
    lines = instant.plan(intent, 1280, 800, (10, 10))
    assert lines == [line]
    assert isinstance(parse_line(lines[0], width=1280, height=800), Command)


@pytest.mark.parametrize(
    "text, line",
    [
        ("again", "scroll 10 10 0 360"),
        ("Again!", "scroll 10 10 0 360"),
        ("again please", "scroll 10 10 0 360"),
        ("a bit more please", "scroll 10 10 0 180"),
        ("keep scrolling", "scroll 10 10 0 360"),
        ("can you scroll more?", "scroll 10 10 0 360"),
        ("another one", "scroll 10 10 0 360"),
        ("do it again", None),
        ("again?", None),
    ],
)
def test_repeat_phrasings_after_a_scroll(text, line):
    intent = instant.match(text, last_scroll=(100.0, 0, 360), now=101.0, platform="macos")
    if line is None:
        assert intent is None
    else:
        assert instant.plan(intent, 1280, 800, (10, 10)) == [line]
    assert instant.match(text, platform="macos") is None  # no scroll just before: nothing to repeat
