"""Unit tests for optional user accounts, AI login gate, and augmented Ask tools."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.verso import auth as USER_AUTH
from services.verso.chat.config import ChatConfig
from services.verso.chat.routes import _AugmentedToolbox, chat_router
from services.verso.chat.steps import label as step_label


def test_scrypt_password_hash_and_verify() -> None:
    h = USER_AUTH.hash_password("archival-pass-1945")
    assert h.startswith("scrypt$")
    assert USER_AUTH.verify_password("archival-pass-1945", h) is True
    assert USER_AUTH.verify_password("wrong-password", h) is False
    assert USER_AUTH.verify_password("archival-pass-1945", "invalid") is False


def test_auth_required_for_ai_flag(monkeypatch: Any) -> None:
    monkeypatch.delenv("VERSO_AUTH_REQUIRED_FOR_AI", raising=False)
    assert USER_AUTH.auth_required_for_ai() is False
    monkeypatch.setenv("VERSO_AUTH_REQUIRED_FOR_AI", "1")
    assert USER_AUTH.auth_required_for_ai() is True
    monkeypatch.setenv("VERSO_AUTH_REQUIRED_FOR_AI", "false")
    assert USER_AUTH.auth_required_for_ai() is False


def test_oauth_provider_detection(monkeypatch: Any) -> None:
    for p in ("GOOGLE", "GITHUB", "ORCID"):
        monkeypatch.delenv(f"VERSO_OAUTH_{p}_CLIENT_ID", raising=False)
        monkeypatch.delenv(f"VERSO_OAUTH_{p}_CLIENT_SECRET", raising=False)
    assert USER_AUTH.configured_oauth_providers() == []

    monkeypatch.setenv("VERSO_OAUTH_GOOGLE_CLIENT_ID", "gid")
    monkeypatch.setenv("VERSO_OAUTH_GOOGLE_CLIENT_SECRET", "gsec")
    monkeypatch.setenv("VERSO_OAUTH_ORCID_CLIENT_ID", "oid")
    monkeypatch.setenv("VERSO_OAUTH_ORCID_CLIENT_SECRET", "osec")
    provs = USER_AUTH.configured_oauth_providers()
    assert [p["id"] for p in provs] == ["google", "orcid"]


def test_oauth_state_roundtrip_and_tamper(monkeypatch: Any) -> None:
    monkeypatch.setenv("VERSO_AUTH_SECRET", "test-secret-xyz")
    tok = USER_AUTH._sign_state({"provider": "google", "next": "/provenance/ask", "ts": time.time()})
    payload = USER_AUTH._verify_state(tok)
    assert payload is not None
    assert payload["provider"] == "google"
    assert payload["next"] == "/provenance/ask"
    assert USER_AUTH._verify_state(tok + "tamper") is None


def test_step_labels_for_augmented_agent_tools() -> None:
    assert "gap" in step_label("trace_work_gaps", {"work_id": "notice:MNR00380"}).lower()
    assert "visual" in step_label("visual_leads_for_record", {"record_id": "munich:7620"}).lower()


def test_augmented_toolbox_dispatches_local_tools_and_delegates_mcp() -> None:
    class FakeMCP:
        instructions = "base instructions"
        specs = [{"name": "search_works", "description": "mcp search", "inputSchema": {"type": "object"}}]

        def __init__(self) -> None:
            self.called: list[tuple[str, dict[str, Any]]] = []

        async def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
            self.called.append((name, args))
            return f"mcp:{name}", False

    mcp = FakeMCP()
    extra = {
        "trace_work_gaps": (
            {"name": "trace_work_gaps", "description": "Inspect gaps", "inputSchema": {"type": "object"}},
            lambda args: (json.dumps({"work_id": args.get("work_id"), "has_1933_1945_gap": True}), False),
        ),
    }
    box = _AugmentedToolbox(mcp, extra)
    assert [d["name"] for d in box.specs] == ["search_works", "trace_work_gaps"]

    async def _run() -> None:
        out_local, err_local = await box.call("trace_work_gaps", {"work_id": "w1"})
        assert not err_local
        assert '"has_1933_1945_gap": true' in out_local
        out_mcp, err_mcp = await box.call("search_works", {"q": "Rembrandt"})
        assert not err_mcp and out_mcp == "mcp:search_works"
        assert mcp.called == [("search_works", {"q": "Rembrandt"})]

    asyncio.run(_run())


def test_chat_router_login_gate_when_required(monkeypatch: Any, tmp_path: Any) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    cfg = ChatConfig(
        provider="openai",
        model="gpt-6-luna",
        mcp_url="http://127.0.0.1:9999/mcp",
        generation="test-gen",
        ledger_path=tmp_path / "ledger.jsonl",
        key_vars=("OPENAI_KEY_FILE", "OPENAI_API_KEY"),
    )
    current_user: dict[str, Any] = {"user": None}

    app = FastAPI()
    app.include_router(
        chat_router(
            cfg=cfg,
            user_resolver=lambda _req: current_user["user"],
            require_login=True,
        )
    )
    client = TestClient(app)

    # Anonymous: config reports login_required, POST /chat returns 401
    r_cfg = client.get("/api/atlas/provenance/chat/config")
    assert r_cfg.status_code == 200
    body = r_cfg.json()
    assert body["access"] == "login_required"
    assert body["auth_required"] is True
    assert body["authenticated"] is False

    r_chat = client.post("/api/atlas/provenance/chat", json={"question": "Who was Karl Haberstock?"})
    assert r_chat.status_code == 401
    assert r_chat.json()["detail"]["code"] == "login_required"

    # Signed-in: config unlocks
    current_user["user"] = {"id": "usr_test1", "email": "researcher@mit.edu", "display_name": "Researcher"}
    r_cfg2 = client.get("/api/atlas/provenance/chat/config")
    assert r_cfg2.status_code == 200
    body2 = r_cfg2.json()
    assert body2["access"] == "open"
    assert body2["authenticated"] is True
