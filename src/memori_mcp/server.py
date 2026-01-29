from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

from memori import Memori


# ---- Security / validation helpers ----

_SAFE_ID = re.compile(r"^[a-zA-Z0-9:_\-\.]{1,128}$")


def _require_safe_id(value: str, field: str) -> str:
    if not _SAFE_ID.match(value):
        raise ValueError(
            f"Invalid {field}. Use 1-128 chars of [a-zA-Z0-9:_-.] (got {value!r})."
        )
    return value


def _cap_text(text: str, *, max_len: int, field: str) -> str:
    if len(text) > max_len:
        raise ValueError(f"{field} too long ({len(text)} chars). Max is {max_len}.")
    return text


# ---- Config ----


@dataclass(frozen=True)
class Settings:
    db_url: str
    default_entity_id: str
    default_process_id: str
    require_explicit_scope: bool


def load_settings() -> Settings:
    db_url = os.getenv("MEMORI_MCP_DB", "sqlite:///./memori.db")

    # Defaults are intentionally conservative and local-only.
    default_entity_id = os.getenv("MEMORI_MCP_ENTITY_ID") or os.getenv("USER") or "local"

    # process_id default should avoid cross-repo memory contamination.
    cwd_name = os.path.basename(os.getcwd()) or "cwd"
    default_process_id = os.getenv("MEMORI_MCP_PROCESS_ID") or cwd_name

    require_explicit_scope = os.getenv("MEMORI_MCP_REQUIRE_SCOPE", "0") == "1"

    return Settings(
        db_url=db_url,
        default_entity_id=_require_safe_id(default_entity_id, "entity_id"),
        default_process_id=_require_safe_id(default_process_id, "process_id"),
        require_explicit_scope=require_explicit_scope,
    )


def _connect_factory(db_url: str):
    # Keep dependencies minimal: if DB url is sqlite:///..., use stdlib sqlite3.
    if db_url.startswith("sqlite:///"):
        import sqlite3

        path = db_url.removeprefix("sqlite:///")

        def _connect():
            return sqlite3.connect(path)

        return _connect

    # For non-sqlite, let Memori users pass a connection factory in their own deployments.
    raise RuntimeError(
        "MEMORI_MCP_DB currently supports sqlite:/// URLs only in the reference server. "
        "For Postgres/MySQL/Mongo, run your own companion service and pass a custom conn factory."
    )


# ---- MCP tool schemas ----


class RememberInput(BaseModel):
    text: str = Field(..., description="Text to store as memory (decisions, preferences, TODOs).")
    entity_id: str | None = Field(None, description="Optional entity scope (defaults to env/user).")
    process_id: str | None = Field(None, description="Optional process scope (defaults to repo/cwd).")
    session_id: str | None = Field(None, description="Optional session id for grouping.")
    kind: Literal["note", "preference", "todo", "decision"] = Field(
        "note", description="Optional hint for how you are storing this memory."
    )


class RecallInput(BaseModel):
    query: str = Field(..., description="What to recall.")
    limit: int = Field(5, ge=1, le=20, description="Max results.")
    entity_id: str | None = Field(None, description="Optional entity scope (defaults to env/user).")
    process_id: str | None = Field(None, description="Optional process scope (defaults to repo/cwd).")
    session_id: str | None = Field(None, description="Optional session id for grouping.")


# ---- MCP server ----


def build_server(settings: Settings) -> FastMCP:
    mcp = FastMCP("memori")

    conn_factory = _connect_factory(settings.db_url)

    # NOTE: This server does NOT wrap an LLM client. It provides explicit tools.
    # We intentionally avoid intercepting arbitrary LLM traffic from IDE shells.
    memori = Memori(conn=conn_factory)
    memori.config.storage.build()

    def _scope(entity_id: str | None, process_id: str | None) -> tuple[str, str]:
        eid = _require_safe_id(entity_id or settings.default_entity_id, "entity_id")
        pid = _require_safe_id(process_id or settings.default_process_id, "process_id")
        return eid, pid

    @mcp.tool(name="memori.remember", description="Store a memory snippet in Memori.")
    def remember(inp: RememberInput) -> dict[str, Any]:
        """Persist a memory snippet.

        Security/DX note:
        - This tool stores a *fact-like* record directly (with embeddings) so recall works
          deterministically without requiring the Advanced Augmentation API.
        - IDE shells can call this explicitly after an outcome/decision.
        """

        # Validate and cap inputs (prompt-injection / DoS hardening).
        text = _cap_text(inp.text, max_len=4000, field="text")
        eid, pid = _scope(inp.entity_id, inp.process_id)

        memori.attribution(entity_id=eid, process_id=pid)
        if inp.session_id:
            memori.set_session(_require_safe_id(inp.session_id, "session_id"))

        # Create entity/process/session records (idempotent) and write a fact.
        # We write facts directly so `memori.recall()` can find them immediately.
        from memori.storage._connection import connection_context

        embedding = memori.embed_texts([text], async_=False)

        with connection_context(memori.config.storage.conn_factory) as (conn, adapter, driver):
            entity_pk = driver.entity.create(eid)
            process_pk = driver.process.create(pid)
            driver.session.create(memori.config.session_id, entity_pk, process_pk)
            driver.entity_fact.create(entity_pk, [text], embedding)

            # Commit for DB-API adapters; SQLAlchemy adapters may also use commit.
            try:
                adapter.commit()
            except Exception:
                pass

        return {"ok": True, "entity_id": eid, "process_id": pid, "kind": inp.kind}

    @mcp.tool(name="memori.recall", description="Recall relevant memories from Memori.")
    def recall(inp: RecallInput) -> dict[str, Any]:
        query = _cap_text(inp.query, max_len=512, field="query")
        eid, pid = _scope(inp.entity_id, inp.process_id)

        memori.attribution(entity_id=eid, process_id=pid)
        if inp.session_id:
            memori.set_session(_require_safe_id(inp.session_id, "session_id"))

        results = memori.recall(query, limit=inp.limit)

        # Avoid returning excessive data. Memori returns structured dicts; callers should
        # treat them as untrusted input and render safely.
        return {"ok": True, "results": results}

    return mcp


def main() -> None:
    settings = load_settings()
    server = build_server(settings)

    # Stdio transport is the safest default for IDE integrations.
    server.run()
