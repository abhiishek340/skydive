"""Seen live: the planner spent its first 3-4 turns on "cmd+l, type the URL,
Return", which never loaded the page from Background, before `open` worked.
The app's prompt now says to visit sites with open "https://..."."""

import skydive.policy  # noqa: F401  (a known import cycle: policy first)
from skydive.agent import prompts


def test_the_app_prompt_says_to_open_sites_by_url_not_the_address_bar():
    p = prompts.system_prompt(platform="macos", app_client=True)
    assert 'To go to a website or run a web search, write open "https://..."' in p
    assert "never type into the browser's address bar" in p
    assert "cmd+l focuses a browser address bar" not in p
