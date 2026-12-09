"""Unified Agent Office — FastAPI backend.

Single SQLite DB (`office.db` DELETE journal + FTS5), Unified Memory, Leader-first Orchestrator,
Quota Relay, Approvals, Attention Board (Kanban), and Live Dashboard.
"""
import base64
import hmac
import secrets
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Optional

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*_a, **_kw):
        return False
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import backup, channel, db, memory, orchestrator, telegram_hub, youtube
from app.llm import SUPPORTED_PROVIDERS
from app.models import (
    AgentCreate,
    AgentUpdate,
    ApprovalCreate,
    ChatRequest,
    CommanderAvatarUpload,
    CommanderUpdate,
    HallCreate,
    HallLeadUpdate,
    HallMemberAdd,
    HubSettingsUpdate,
    LogCreate,
    MemoryCreate,
    MemoryUpdate,
    TaskCreate,
    TaskStatus,
    TaskEdit,
    TelegramAccountCreate,
    TelegramBotCreate,
    ToolConnectionCreate,
)

load_dotenv()
BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="AI ARMY — Military Command Base", version="3.0.0")


AGENT_READ = ("/api/tasks", "/api/agents", "/api/halls", "/api/logs", "/api/memory",
              "/api/channel", "/api/youtube/status", "/api/youtube/channel", "/api/youtube/analytics",
              "/api/commander", "/api/providers", "/api/health")


def agent_scope_allows(method: str, path: str) -> bool:
    """What an agent credential may do: read the office, create/assign/update tasks, write logs.

    Deliberately narrow: no exports, no deletes, no agent or hall management, no
    telegram/connection settings, no approvals.
    """
    if path.startswith("/api/db/") or path.startswith("/api/agents/"):
        return False
    if method in ("GET", "HEAD"):
        return path in AGENT_READ
    if method == "POST":
        return path in ("/api/tasks", "/api/logs")
    if method == "PATCH":
        return path.startswith("/api/tasks/")
    return False


@app.middleware("http")
async def office_gate(request: Request, call_next):
    """Owner token for the whole office, plus a narrow agent credential. Everything under /api is private except health."""
    path = request.url.path
    if path.startswith("/api/") and path != "/api/health":
        agent_token = (request.headers.get("x-agent-token") or "").strip()
        if agent_token:
            with db.connect() as conn:
                agent_id = db.agent_by_token(conn, agent_token)
            if agent_id is None:
                return JSONResponse({"detail": "Bad agent token"}, status_code=401)
            if not agent_scope_allows(request.method, path):
                return JSONResponse({"detail": "This agent credential is not allowed on this route"}, status_code=403)
            request.state.agent_id = agent_id
            response = await call_next(request)
            backup.maybe_backup()
            return response
        expected = youtube.admin_token()
        given = (request.headers.get("x-office-token") or request.headers.get("x-admin-token") or "").strip()
        if not expected:
            return JSONResponse({"detail": "Office token is not set on this server"}, status_code=503)
        if not hmac.compare_digest(given, expected):
            return JSONResponse({"detail": "Bad or missing X-Office-Token"}, status_code=401)
    response = await call_next(request)
    backup.maybe_backup()
    return response
db.init_db()
UPLOADS_DIR = STATIC_DIR / "uploads"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)


# ---- Supreme Commander Profile ----
@app.get("/api/commander")
def get_commander():
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM commander_profile WHERE id=1").fetchone()
    return dict(row) if row else {"id": 1, "name": "القائد الأعلى", "title": "Supreme Commander", "avatar_url": ""}


@app.put("/api/commander")
def update_commander(payload: CommanderUpdate):
    fields = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not fields:
        return get_commander()
    with db.connect() as conn:
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE commander_profile SET {sets}, updated_at=datetime('now') WHERE id=1", tuple(fields.values()))
        row = conn.execute("SELECT * FROM commander_profile WHERE id=1").fetchone()
    return dict(row)


@app.post("/api/commander/avatar")
def upload_commander_avatar(payload: CommanderAvatarUpload):
    m = re.match(r"^data:image/(png|jpeg|jpg|webp|gif);base64,(.+)$", payload.data_url.strip(), re.DOTALL)
    if not m:
        raise HTTPException(status_code=400, detail="Invalid image data URL")
    ext = "jpg" if m.group(1) == "jpeg" else m.group(1)
    raw = base64.b64decode(m.group(2))
    out = UPLOADS_DIR / f"commander.{ext}"
    out.write_bytes(raw)
    url = f"/static/uploads/commander.{ext}"
    with db.connect() as conn:
        conn.execute("UPDATE commander_profile SET avatar_url=?, updated_at=datetime('now') WHERE id=1", (url,))
        row = conn.execute("SELECT * FROM commander_profile WHERE id=1").fetchone()
    return dict(row)


@app.get("/api/health")
def health():
    with db.connect() as conn:
        agents = conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0]
        leader = conn.execute("SELECT name FROM agents WHERE is_leader=1").fetchone()
    return {"status": "ok", "agents": agents, "leader": leader[0] if leader else None}


@app.get("/api/providers")
def providers():
    return SUPPORTED_PROVIDERS


# ---- Single DB Stats & Export ----
@app.get("/api/db/stats")
def db_stats():
    return db.get_db_stats()


@app.get("/api/db/export")
def db_export():
    return db.export_db_snapshot()


@app.post("/api/agents/{agent_id}/credential")
def issue_agent_credential(agent_id: int):
    """Issue (or rotate) an agent's own scoped credential. Owner token only."""
    with db.connect() as conn:
        if not conn.execute("SELECT id FROM agents WHERE id=?", (agent_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Agent not found")
        token = "agt_" + secrets.token_urlsafe(32)
        conn.execute("UPDATE agents SET office_token=? WHERE id=?", (token, agent_id))
    return {"agent_id": agent_id, "office_token": token}


# ---- Agents ----
@app.get("/api/agents")
def list_agents():
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM agents ORDER BY is_leader DESC, id").fetchall()
        halls_of = db.hall_ids_by_agent(conn)
    out = []
    for r in rows:
        d = db.row_to_dict(r)
        d["hall_ids"] = halls_of.get(d["id"], [])
        out.append(d)
    return out


@app.post("/api/agents", status_code=201)
def create_agent(payload: AgentCreate):
    with db.connect() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO agents (name, role, provider, model, api_key, system_prompt, personality, "
                "telegram_bot_token, telegram_username, fallback_provider, fallback_model, custom_base_url, rank, hall_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    payload.name,
                    payload.role,
                    payload.provider,
                    payload.model,
                    payload.api_key,
                    payload.system_prompt,
                    payload.personality,
                    payload.telegram_bot_token,
                    payload.telegram_username,
                    payload.fallback_provider,
                    payload.fallback_model,
                    payload.custom_base_url,
                    payload.rank,
                    payload.hall_id,
                ),
            )
            agent_id = cur.lastrowid
            if payload.hall_id is not None:
                conn.execute("INSERT OR IGNORE INTO hall_members (agent_id, hall_id) VALUES (?,?)", (agent_id, payload.hall_id))
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Could not create agent (name must be unique): {e}")
        row = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
    return db.row_to_dict(row)


@app.get("/api/agents/{agent_id}")
def get_agent(agent_id: int):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Agent not found")
    return db.row_to_dict(row)


@app.put("/api/agents/{agent_id}")
def update_agent(agent_id: int, payload: AgentUpdate):
    fields = {k: v for k, v in payload.model_dump().items() if v is not None}
    for secret in ("api_key", "telegram_bot_token"):
        if fields.get(secret) == "***":
            fields.pop(secret)
    if not fields:
        return get_agent(agent_id)
    with db.connect() as conn:
        if not conn.execute("SELECT id FROM agents WHERE id=?", (agent_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Agent not found")
        old_hall = conn.execute("SELECT hall_id FROM agents WHERE id=?", (agent_id,)).fetchone()["hall_id"]
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE agents SET {sets} WHERE id=?", (*fields.values(), agent_id))
        if "hall_id" in fields and fields["hall_id"] != old_hall:
            # Moving the primary hall: leave the old one, join the new one. Other memberships stay.
            if old_hall is not None:
                conn.execute("DELETE FROM hall_members WHERE agent_id=? AND hall_id=?", (agent_id, old_hall))
            conn.execute("INSERT OR IGNORE INTO hall_members (agent_id, hall_id) VALUES (?,?)", (agent_id, fields["hall_id"]))
        row = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
    return db.row_to_dict(row)


@app.delete("/api/agents/{agent_id}")
def delete_agent(agent_id: int):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Agent not found")
        if row["is_leader"]:
            raise HTTPException(status_code=400, detail="Cannot delete the leader. Make another agent leader first.")
        conn.execute("DELETE FROM agents WHERE id=?", (agent_id,))
    return {"deleted": agent_id}


@app.post("/api/agents/{agent_id}/make-leader")
def make_leader(agent_id: int):
    with db.connect() as conn:
        if not db.make_leader(conn, agent_id):
            raise HTTPException(status_code=404, detail="Agent not found")
        conn.execute(
            "INSERT INTO logs (agent_id, channel, role, content) VALUES (?,?,?,?)",
            (agent_id, "dashboard", "system", "Agent was set as leader (previous leader unset)."),
        )
        row = conn.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
    return db.row_to_dict(row)


# ---- Unified Memory Vault ----
@app.get("/api/memory")
def get_memory(q: Optional[str] = None, scope: Optional[str] = None, agent_id: Optional[int] = None, limit: int = 100):
    if q and q.strip():
        return memory.search_memory(q.strip(), agent_id=agent_id, scope=scope, limit=limit)
    return memory.list_memories(scope=scope, agent_id=agent_id, limit=limit)


@app.post("/api/memory", status_code=201)
def create_memory(payload: MemoryCreate):
    return memory.add_memory(
        content=payload.content,
        scope=payload.scope,
        agent_id=payload.agent_id,
        category=payload.category,
        tags=payload.tags,
        importance=payload.importance,
    )


@app.put("/api/memory/{memory_id}")
def edit_memory(memory_id: int, payload: MemoryUpdate):
    updated = memory.update_memory(memory_id, **payload.model_dump())
    if not updated:
        raise HTTPException(status_code=404, detail="Memory item not found")
    return updated


@app.delete("/api/memory/{memory_id}")
def remove_memory(memory_id: int):
    if not memory.delete_memory(memory_id):
        raise HTTPException(status_code=404, detail="Memory item not found")
    return {"deleted": memory_id}


# ---- Tasks (Attention Board / Kanban) ----
@app.get("/api/tasks")
def list_tasks():
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT t.*, a.name AS assignee_name FROM tasks t "
            "LEFT JOIN agents a ON a.id = t.assignee_agent_id ORDER BY t.id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/tasks", status_code=201)
def create_task(payload: TaskCreate):
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO tasks (title, description, status, assignee_agent_id) VALUES (?,?,?,?)",
            (payload.title, payload.description, payload.status, payload.assignee_agent_id),
        )
        row = conn.execute(
            "SELECT t.*, a.name AS assignee_name FROM tasks t "
            "LEFT JOIN agents a ON a.id = t.assignee_agent_id WHERE t.id=?",
            (cur.lastrowid,),
        ).fetchone()
    return dict(row)


@app.patch("/api/tasks/{task_id}")
def update_task(task_id: int, payload: TaskEdit):
    fields = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(status_code=400, detail="Nothing to update")
    with db.connect() as conn:
        if not conn.execute("SELECT id FROM tasks WHERE id=?", (task_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Task not found")
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE tasks SET {sets} WHERE id=?", (*fields.values(), task_id))
        row = conn.execute(
            "SELECT t.*, a.name AS assignee_name FROM tasks t "
            "LEFT JOIN agents a ON a.id = t.assignee_agent_id WHERE t.id=?",
            (task_id,),
        ).fetchone()
    return dict(row)


# ---- Logs / messages ----
@app.get("/api/logs")
def list_logs(limit: int = 100, channel: Optional[str] = None):
    with db.connect() as conn:
        if channel and channel != "all":
            rows = conn.execute(
                "SELECT l.*, a.name AS agent_name FROM logs l LEFT JOIN agents a ON a.id=l.agent_id "
                "WHERE l.channel=? ORDER BY l.id DESC LIMIT ?",
                (channel, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT l.*, a.name AS agent_name FROM logs l LEFT JOIN agents a ON a.id=l.agent_id "
                "ORDER BY l.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [dict(r) for r in reversed(rows)]


@app.post("/api/logs", status_code=201)
def create_log(payload: LogCreate):
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO logs (agent_id, session_id, channel, role, content) VALUES (?,?,?,?,?)",
            (payload.agent_id, payload.session_id, payload.channel, payload.role, payload.content),
        )
        row = conn.execute("SELECT * FROM logs WHERE id=?", (cur.lastrowid,)).fetchone()
    return dict(row)


@app.delete("/api/logs/{log_id}")
def delete_log(log_id: int):
    with db.connect() as conn:
        if not conn.execute("SELECT id FROM logs WHERE id=?", (log_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Log not found")
        conn.execute("DELETE FROM logs WHERE id=?", (log_id,))
    return {"deleted": [log_id], "missing": []}


@app.delete("/api/logs")
def delete_logs(ids: str = ""):
    wanted = [int(x) for x in ids.replace(" ", "").split(",") if x.strip().isdigit()]
    if not wanted:
        raise HTTPException(status_code=400, detail="Pass ids=1,2,3")
    marks = ",".join("?" for _ in wanted)
    with db.connect() as conn:
        found = [r["id"] for r in conn.execute(f"SELECT id FROM logs WHERE id IN ({marks})", wanted).fetchall()]
        conn.execute(f"DELETE FROM logs WHERE id IN ({marks})", wanted)
    return {"deleted": found, "missing": [i for i in wanted if i not in found]}


# ---- Approvals ----
@app.get("/api/approvals")
def list_approvals():
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT ap.*, a.name AS agent_name FROM approvals ap "
            "LEFT JOIN agents a ON a.id = ap.agent_id ORDER BY ap.id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/approvals", status_code=201)
def create_approval(payload: ApprovalCreate):
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO approvals (title, description, agent_id) VALUES (?,?,?)",
            (payload.title, payload.description, payload.agent_id),
        )
        row = conn.execute("SELECT * FROM approvals WHERE id=?", (cur.lastrowid,)).fetchone()
    return dict(row)


def _set_approval(approval_id: int, status: str):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Approval not found")
        conn.execute("UPDATE approvals SET status=? WHERE id=?", (status, approval_id))
        row = conn.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
    return dict(row)


@app.post("/api/approvals/{approval_id}/approve")
def approve(approval_id: int):
    return _set_approval(approval_id, "approved")


@app.post("/api/approvals/{approval_id}/reject")
def reject(approval_id: int):
    return _set_approval(approval_id, "rejected")


# ---- Chat (Leader-first Orchestrator) ----
@app.post("/api/chat")
async def chat(payload: ChatRequest):
    if payload.agent_id is not None and payload.hall_id is not None:
        with db.connect() as conn:
            row = conn.execute("SELECT id FROM agents WHERE id=?", (payload.agent_id,)).fetchone()
            member = row is not None and db.in_hall(conn, payload.agent_id, payload.hall_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Agent not found")
        if not member:
            raise HTTPException(status_code=400, detail="That agent is not a member of this hall")
    if payload.mode == "hall" and payload.hall_id is None:
        raise HTTPException(status_code=400, detail="Whole-hall mode needs a hall_id")
    try:
        if payload.mode == "hall":
            res = await orchestrator.run_hall(
                message=payload.message,
                hall_id=payload.hall_id,
                channel=payload.channel,
                session_id=payload.session_id,
            )
            res["salute_agents"] = [r["agent_id"] for r in res.get("hall_replies", [])]
            return res
        res = await orchestrator.run_turn(
            message=payload.message,
            agent_id=payload.agent_id,
            hall_id=payload.hall_id,
            channel=payload.channel,
            session_id=payload.session_id,
            verify=payload.verify,
        )
        salute_ids = [res["agent"]["id"]] if res.get("agent") else []
        res["salute_agents"] = salute_ids
        return res
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/usage")
def usage():
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT a.name AS agent, u.provider, u.model, SUM(u.tokens) AS tokens, "
            "ROUND(SUM(u.cost_usd), 6) AS cost_usd, COUNT(*) AS calls "
            "FROM usage u LEFT JOIN agents a ON a.id=u.agent_id GROUP BY u.agent_id, u.provider, u.model"
        ).fetchall()
    return [dict(r) for r in rows]


# ---- Live channel telemetry (big screen in the 3D command room) ----
@app.get("/api/channel")
def channel_stats(refresh: bool = False):
    return channel.get_channel_stats(force=refresh)


@app.get("/api/halls")
def list_halls():
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT h.*, (SELECT COUNT(*) FROM agents a WHERE a.hall_id = h.id OR a.id IN "
            "(SELECT agent_id FROM hall_members m WHERE m.hall_id = h.id)) AS soldier_count "
            "FROM halls h ORDER BY h.id"
        ).fetchall()]
        for r in rows:
            # Same rule the hall chat uses: the designated lead if he is in this hall,
            # otherwise the highest-ranked agent in this hall, never one from another hall.
            lid = orchestrator._hall_lead_id(conn, r["id"])
            lead = conn.execute("SELECT id, name FROM agents WHERE id=?", (lid,)).fetchone() if lid else None
            r["lead_id"] = lead["id"] if lead else None
            r["lead_name"] = lead["name"] if lead else None
    return rows


@app.post("/api/halls/{hall_id}/lead")
def set_hall_lead(hall_id: int, payload: HallLeadUpdate):
    with db.connect() as conn:
        if not conn.execute("SELECT id FROM halls WHERE id=?", (hall_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Hall not found")
        if payload.agent_id is not None:
            row = conn.execute("SELECT id FROM agents WHERE id=?", (payload.agent_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Agent not found")
            if not db.in_hall(conn, payload.agent_id, hall_id):
                raise HTTPException(status_code=400, detail="That agent is not a member of this hall")
        conn.execute("UPDATE halls SET lead_agent_id=? WHERE id=?", (payload.agent_id, hall_id))
        row = conn.execute("SELECT * FROM halls WHERE id=?", (hall_id,)).fetchone()
    return dict(row)


@app.post("/api/halls/{hall_id}/members")
def add_hall_member(hall_id: int, payload: HallMemberAdd):
    with db.connect() as conn:
        if not conn.execute("SELECT id FROM halls WHERE id=?", (hall_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Hall not found")
        if not conn.execute("SELECT id FROM agents WHERE id=?", (payload.agent_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Agent not found")
        conn.execute("INSERT OR IGNORE INTO hall_members (agent_id, hall_id) VALUES (?,?)", (payload.agent_id, hall_id))
        halls_of = db.hall_ids_by_agent(conn)
    return {"agent_id": payload.agent_id, "hall_ids": halls_of.get(payload.agent_id, [])}


@app.delete("/api/halls/{hall_id}/members/{agent_id}")
def remove_hall_member(hall_id: int, agent_id: int):
    with db.connect() as conn:
        row = conn.execute("SELECT hall_id FROM agents WHERE id=?", (agent_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Agent not found")
        if row["hall_id"] == hall_id:
            raise HTTPException(status_code=400, detail="That is the agent's primary hall; move the agent instead")
        conn.execute("DELETE FROM hall_members WHERE agent_id=? AND hall_id=?", (agent_id, hall_id))
        conn.execute("UPDATE halls SET lead_agent_id=NULL WHERE id=? AND lead_agent_id=?", (hall_id, agent_id))
        halls_of = db.hall_ids_by_agent(conn)
    return {"agent_id": agent_id, "hall_ids": halls_of.get(agent_id, [])}


@app.post("/api/halls", status_code=201)
def create_hall(payload: HallCreate):
    with db.connect() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO halls (name, name_ar, icon, accent_color, description) VALUES (?,?,?,?,?)",
                (payload.name, payload.name_ar or payload.name, payload.icon, payload.accent_color, payload.description),
            )
            row = conn.execute("SELECT * FROM halls WHERE id=?", (cur.lastrowid,)).fetchone()
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Could not create hall: {e}")
    return dict(row)


# ---- Merged Telegram Accounts & Bots Hub ----
@app.get("/api/telegram-hub/accounts")
def list_tg_accounts():
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM telegram_accounts ORDER BY id DESC").fetchall()
    return [db.row_to_dict(r) for r in rows]


@app.post("/api/telegram-hub/accounts", status_code=201)
def create_tg_account(payload: TelegramAccountCreate):
    with db.connect() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO telegram_accounts (label, phone, username, encrypted_session, status) VALUES (?,?,?,?,?)",
                (payload.label, payload.phone, payload.username, payload.encrypted_session,
                 "CONNECTED" if payload.encrypted_session else "PENDING"),
            )
            row = conn.execute("SELECT * FROM telegram_accounts WHERE id=?", (cur.lastrowid,)).fetchone()
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Could not add Telegram account: {e}")
    return db.row_to_dict(row)


@app.delete("/api/telegram-hub/accounts/{acc_id}")
def delete_tg_account(acc_id: int):
    with db.connect() as conn:
        conn.execute("DELETE FROM telegram_accounts WHERE id=?", (acc_id,))
    return {"deleted": acc_id}


@app.get("/api/telegram-hub/bots")
def list_tg_bots():
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT b.*, a.name AS agent_name, acc.label AS account_label "
            "FROM telegram_bots b "
            "LEFT JOIN agents a ON a.id = b.agent_id "
            "LEFT JOIN telegram_accounts acc ON acc.id = b.account_id "
            "ORDER BY b.id DESC"
        ).fetchall()
    return [db.row_to_dict(r) for r in rows]


@app.post("/api/telegram-hub/bots", status_code=201)
def create_tg_bot(payload: TelegramBotCreate):
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO telegram_bots (account_id, agent_id, name, username, encrypted_token, group_chat_id, auto_reply) "
            "VALUES (?,?,?,?,?,?,?)",
            (payload.account_id, payload.agent_id, payload.name, payload.username,
             payload.encrypted_token, payload.group_chat_id, 1 if payload.auto_reply else 0),
        )
        # Also sync token onto linked soldier if agent_id is provided
        if payload.agent_id and payload.encrypted_token:
            conn.execute(
                "UPDATE agents SET telegram_bot_token=?, telegram_username=? WHERE id=?",
                (payload.encrypted_token, payload.username, payload.agent_id),
            )
        row = conn.execute("SELECT * FROM telegram_bots WHERE id=?", (cur.lastrowid,)).fetchone()
    return db.row_to_dict(row)


@app.post("/api/telegram-hub/bots/{bot_id}/verify")
async def verify_tg_bot(bot_id: int):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM telegram_bots WHERE id=?", (bot_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Bot not found")
    res = await telegram_hub.verify_telegram_bot_token(row["encrypted_token"])
    with db.connect() as conn:
        conn.execute(
            "UPDATE telegram_bots SET status=?, username=COALESCE(NULLIF(?,''), username) WHERE id=?",
            ("VERIFIED" if res.get("ok") else "ERROR", res.get("username", ""), bot_id),
        )
    return res


@app.delete("/api/telegram-hub/bots/{bot_id}")
def delete_tg_bot(bot_id: int):
    with db.connect() as conn:
        conn.execute("DELETE FROM telegram_bots WHERE id=?", (bot_id,))
    return {"deleted": bot_id}


@app.get("/api/telegram-hub/settings")
def get_hub_settings():
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM hub_settings WHERE id=1").fetchone()
    return db.row_to_dict(row) if row else {}


@app.put("/api/telegram-hub/settings")
def update_hub_settings(payload: HubSettingsUpdate):
    fields = {k: v for k, v in payload.model_dump().items() if v is not None and v != "***"}
    if fields:
        with db.connect() as conn:
            sets = ", ".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE hub_settings SET {sets} WHERE id=1", tuple(fields.values()))
    return get_hub_settings()


# ---- Direct Tool Login & Connections Center ----
@app.get("/api/connections")
def list_connections():
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM tool_connections ORDER BY id DESC").fetchall()
    return [db.row_to_dict(r) for r in rows]


@app.post("/api/connections", status_code=201)
def create_connection(payload: ToolConnectionCreate):
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO tool_connections (tool_id, name, auth_type, secret_value, base_url, status) VALUES (?,?,?,?,?,?)",
            (payload.tool_id, payload.name, payload.auth_type, payload.secret_value, payload.base_url, "connected"),
        )
        row = conn.execute("SELECT * FROM tool_connections WHERE id=?", (cur.lastrowid,)).fetchone()
    return db.row_to_dict(row)


@app.post("/api/connections/{conn_id}/verify")
async def verify_connection(conn_id: int):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM tool_connections WHERE id=?", (conn_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Connection not found")
    res = await telegram_hub.verify_tool_connection(dict(row))
    status = "verified" if res.get("ok") else "error"
    with db.connect() as conn:
        conn.execute(
            "UPDATE tool_connections SET status=?, last_verified_at=datetime('now') WHERE id=?",
            (status, conn_id),
        )
    return res


@app.delete("/api/connections/{conn_id}")
def delete_connection(conn_id: int):
    with db.connect() as conn:
        conn.execute("DELETE FROM tool_connections WHERE id=?", (conn_id,))
    return {"deleted": conn_id}


# ---- YouTube channel link (upload + analytics) ----
def _require_admin(request: Request) -> None:
    """Uploads and deletions change the channel, so they need the office admin token."""
    expected = youtube.admin_token()
    if not expected:
        raise HTTPException(status_code=503, detail="Admin token is not set on this server")
    given = request.headers.get("x-office-token") or request.headers.get("x-admin-token") or ""
    if not hmac.compare_digest(given.strip(), expected):
        raise HTTPException(status_code=401, detail="Bad or missing X-Office-Token")


def _redirect_uri(request: Request) -> str:
    return str(request.base_url).rstrip("/") + "/oauth2callback"


@app.get("/api/youtube/status")
def youtube_status():
    return youtube.status()


@app.get("/api/youtube/oauth/start")
def youtube_oauth_start(request: Request):
    try:
        return RedirectResponse(youtube.auth_url(_redirect_uri(request)))
    except youtube.YouTubeError as e:
        raise HTTPException(status_code=503, detail=str(e))


@app.get("/oauth2callback")
def youtube_oauth_callback(request: Request, code: str = "", error: str = "", state: str = ""):
    if error:
        return HTMLResponse(f"<h1>Consent was refused</h1><p>{error}</p>", status_code=400)
    if not code:
        raise HTTPException(status_code=400, detail="Missing code")
    try:
        youtube.exchange_code(code, _redirect_uri(request))
    except youtube.YouTubeError as e:
        return HTMLResponse(f"<h1>The channel link failed</h1><p>{e}</p>", status_code=400)
    channel = (youtube.status().get("channel") or {})
    return HTMLResponse(
        "<h1>The channel is connected</h1>"
        f"<p>{channel.get('title', '')} ({channel.get('id', '')})</p>"
        "<p>You can close this tab and go back to the office.</p>"
    )


@app.get("/api/youtube/channel")
def youtube_channel():
    try:
        return {"channel": youtube.channel_info(), "recent": youtube.recent_videos(5)}
    except youtube.YouTubeError as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.get("/api/youtube/analytics")
def youtube_analytics(days: int = 28, dimensions: str = ""):
    try:
        return youtube.analytics(days=days, dimensions=dimensions)
    except youtube.YouTubeError as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.post("/api/youtube/upload")
async def youtube_upload(
    request: Request,
    title: str = "",
    privacy: str = "private",
    description: str = "",
    tags: str = "",
    category_id: str = "24",
    publish_at: str = "",
    default_language: str = "",
    made_for_kids: bool = False,
):
    """Upload one video: the raw video bytes are the request body.

    Optional query fields: title, description, privacy (private/unlisted/public),
    tags (comma separated), category_id, publish_at (ISO 8601, schedules a public
    release), default_language, made_for_kids.
    """
    _require_admin(request)
    tmp = Path(tempfile.gettempdir()) / f"yt-upload-{int(time.time() * 1000)}.mp4"
    size = 0
    try:
        with tmp.open("wb") as out:
            async for chunk in request.stream():
                out.write(chunk)
                size += len(chunk)
        if not size:
            raise HTTPException(status_code=400, detail="Empty body: send the video bytes as the request body")
        return youtube.upload_video(
            str(tmp),
            title=title or tmp.stem,
            description=description,
            privacy=privacy,
            tags=[t.strip() for t in tags.split(",") if t.strip()],
            category_id=category_id or "24",
            publish_at=publish_at,
            default_language=default_language,
            made_for_kids=made_for_kids,
        )
    except youtube.YouTubeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    finally:
        tmp.unlink(missing_ok=True)


@app.get("/api/youtube/video/{video_id}")
def youtube_video_row(video_id: str):
    """Read one video back, including its scheduled publish time."""
    try:
        return youtube.video_row(video_id)
    except youtube.YouTubeError as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.post("/api/youtube/video/{video_id}/schedule")
def youtube_video_schedule(video_id: str, request: Request, publish_at: str = ""):
    """Set publishAt on an uploaded private video."""
    _require_admin(request)
    if not publish_at:
        raise HTTPException(status_code=400, detail="publish_at is required, ISO 8601 such as 2026-12-09T23:05:00Z")
    try:
        return youtube.schedule_video(video_id, publish_at)
    except youtube.YouTubeError as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.post("/api/youtube/video/{video_id}/thumbnail")
async def youtube_set_thumbnail(video_id: str, request: Request):
    """Set a custom thumbnail: the raw image bytes are the request body."""
    _require_admin(request)
    tmp = Path(tempfile.gettempdir()) / f"yt-thumb-{int(time.time() * 1000)}.jpg"
    size = 0
    try:
        with tmp.open("wb") as out:
            async for chunk in request.stream():
                out.write(chunk)
                size += len(chunk)
        if not size:
            raise HTTPException(status_code=400, detail="Empty body: send the image bytes as the request body")
        if size > 2 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Thumbnail must be under 2 MB")
        return youtube.set_thumbnail(video_id, str(tmp))
    except youtube.YouTubeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    finally:
        tmp.unlink(missing_ok=True)


@app.delete("/api/youtube/video/{video_id}")
def youtube_delete(video_id: str, request: Request):
    _require_admin(request)
    try:
        return youtube.delete_video(video_id)
    except youtube.YouTubeError as e:
        raise HTTPException(status_code=409, detail=str(e))


# ---- Public privacy notice (needed for the Google OAuth consent screen) ----
PRIVACY_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>AI ARMY Office — Privacy</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{font-family:system-ui,sans-serif;max-width:44rem;margin:3rem auto;padding:0 1rem;line-height:1.6;color:#111}h1{font-size:1.4rem}</style>
</head><body>
<h1>AI ARMY Office — Privacy</h1>
<p>AI ARMY Office is a private dashboard that Mahmoud Elkholy runs for his own YouTube channel. It is not a public service and it has no other users.</p>
<h2>What it stores</h2>
<p>Agents, tasks, notes and settings are kept in a local database on the server that hosts the app (PythonAnywhere). If the channel owner connects his Google account, the app stores an OAuth refresh token so it can act on that channel without asking him to sign in each time.</p>
<h2>What it does with YouTube data</h2>
<p>With that connection the app uploads videos the owner chooses, and reads the channel's public statistics and its YouTube Analytics reports so the dashboard can show real numbers. Nothing is sold, and no data is shared with third parties. The app does not read any other Google service.</p>
<h2>Removing access</h2>
<p>The owner can revoke the app's access at any time at <a href="https://myaccount.google.com/permissions">myaccount.google.com/permissions</a>, which deletes the grant on Google's side.</p>
<h2>Contact</h2>
<p>marshelkholyo@gmail.com</p>
</body></html>"""


@app.get("/privacy")
def privacy():
    return HTMLResponse(PRIVACY_HTML)


# ---- Dashboard (static) ----
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")
