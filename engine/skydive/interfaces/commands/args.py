"""Config from the command line, shared by every subcommand."""

from __future__ import annotations

import argparse

from skydive.system.config import Config, load_config


def apply_key_envs(cfg: Config, pairs: list[str] | None) -> None:
    for pair in pairs or []:
        vendor, sep, env = pair.partition("=")
        if not sep or not env:
            raise SystemExit(f"--key-env expects VENDOR=ENV_NAME, got {pair!r}")
        cfg.set_key_env(vendor.strip().lower(), env.strip())


def add_never_touch(cfg: Config, apps: list[str]) -> int:
    """Like every config layer, the command line and SkyDive.app's stdin
    settings only add never-touch apps (P-12, P-31). Returns how many were new."""
    listed = list(cfg.never_touch)
    for app in (a.strip() for a in apps):
        if app and app not in listed:
            listed.append(app)
    added = len(listed) - len(cfg.never_touch)
    cfg.never_touch = listed
    return added


def config_from_args(args: argparse.Namespace) -> Config:
    overrides = {
        "provider": getattr(args, "provider", None),
        "decider": getattr(args, "decider", None),
        "max_turns": getattr(args, "max_turns", None),
        "fps": getattr(args, "fps", None),
        "display": getattr(args, "display", None),
        "stt": getattr(args, "stt", None),
        "stt_language": getattr(args, "stt_language", None),
        "runs_dir": getattr(args, "runs_dir", None),
        "pointer": getattr(args, "pointer", None),
        # The app's fallback list (T10.5): only when given, so a config file's list stays otherwise.
        "fallback": list(args.fallback) if getattr(args, "fallback", None) else None,
        # The app's brain settings (P-16): checked by load_config like the config file's.
        "act_min_confidence": getattr(args, "act_min_confidence", None),
        "context_tokens": getattr(args, "context_tokens", None),
        "compact_at": getattr(args, "compact_at", None),
        # Settings > Privacy (P-25): the app passes on or off, so its switch decides.
        "receipt_pictures": {"on": True, "off": False}.get(getattr(args, "receipt_pictures", None) or ""),
    }
    cfg = load_config(getattr(args, "config", None), overrides)
    from skydive.voice.stt import normalize_language

    try:
        cfg.stt_language = normalize_language(cfg.stt_language)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    if getattr(args, "never_touch", None):
        add_never_touch(cfg, args.never_touch)
    if getattr(args, "exclude_app", None):
        cfg.exclude_bundle_ids = list(cfg.exclude_bundle_ids) + list(args.exclude_app)
    apply_key_envs(cfg, getattr(args, "key_env", None))
    return cfg
