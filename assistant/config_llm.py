"""LLM configuration: OpenAI-compatible endpoint via environment / .env.

    LLM_BASE_URL  e.g. https://api.openai.com/v1  (or a gateway URL)
    LLM_API_KEY   your key (never commit; keep it in .env)
    LLM_MODEL     e.g. gpt-4o, gpt-4o-mini, or a gateway model id

If no key is configured the assistant runs in DEMO MODE with a deterministic
fake client that still exercises the real tool layer — every number it shows
comes from the same read-only tools.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"

DEFAULTS = {
    "LLM_BASE_URL": "https://api.openai.com/v1",
    "LLM_MODEL": "gpt-4o",
}


def _read_env_file() -> dict:
    vals: dict = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            vals[k.strip()] = v.strip().strip('"').strip("'")
    return vals


def load_llm_config(session_overrides: dict | None = None) -> dict:
    """Resolve config precedence: session (sidebar) > Streamlit secrets (cloud)
    > environment > .env > defaults."""
    file_vals = _read_env_file()
    try:
        import streamlit as st
        secrets = {k: st.secrets.get(k) for k in
                   ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")}
    except Exception:
        secrets = {}
    cfg = {}
    for key in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        override = (session_overrides or {}).get(key)
        cfg[key] = (override or secrets.get(key) or os.environ.get(key)
                    or file_vals.get(key) or DEFAULTS.get(key) or "")
    cfg["demo_mode"] = not cfg["LLM_API_KEY"]
    return cfg


def make_client(cfg: dict):
    """Return an OpenAI-compatible client, or the deterministic fake client."""
    if cfg.get("demo_mode"):
        from assistant.agent import FakeClient
        return FakeClient()
    from assistant.agent import OpenAIClient
    return OpenAIClient(base_url=cfg["LLM_BASE_URL"], api_key=cfg["LLM_API_KEY"],
                        model=cfg["LLM_MODEL"])
