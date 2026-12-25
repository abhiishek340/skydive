"""The planner is told never to pick a profile or account for the user. Seen
live: Chrome showed "Who's using Chrome?" after a restart, and the model wrote
"Chrome is showing the profile chooser, so I'll pick a profile first" and
chose one, so the task ran in a profile with other sign-ins. Which profile
to use is the user's choice."""

from skydive.agent.prompts import system_prompt


def test_the_drive_prompt_says_to_ask_which_profile():
    for platform in ("macos", "windows", "linux"):
        text = system_prompt(platform=platform)
        assert "Never pick a profile or account for the user" in text, platform
        assert "Who's using Chrome?" in text
