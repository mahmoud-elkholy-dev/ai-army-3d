"""Multi-Agent Orchestrator: Leader-first Triage, Handoff, Unified Memory, and Peer Review."""
import os
import re
from typing import Optional

from app import channel as channel_telemetry, db, memory
from app.llm import chat as llm_chat, estimate_cost_usd

HANDOFF_RE = re.compile(r"HANDOFF:\s*@?([\w\-]+)\s*\|\s*(.+)", re.IGNORECASE)
REMEMBER_RE = re.compile(r"\[REMEMBER:\s*(.+?)\]", re.IGNORECASE)


def _strip_directives(text: str) -> str:
    """Remove HANDOFF / [REMEMBER: ...] machine lines from text a person will read."""
    t = HANDOFF_RE.sub("", text or "")
    t = REMEMBER_RE.sub("", t)
    t = re.sub(r"[ \t]+$", "", t, flags=re.MULTILINE)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _load_agent(conn, agent_id: Optional[int]) -> Optional[dict]:
    if agent_id is not None:
        row = conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
    else:
        row = conn.execute("SELECT * FROM agents WHERE is_leader = 1").fetchone()
    if not row:
        return None
    d = dict(row)
    d["_api_key"] = row["api_key"]
    return d


def _specialist_roster(conn, exclude_id: int, hall_id: Optional[int] = None) -> list[dict]:
    sql = "SELECT id, name, role, provider, model FROM agents WHERE id != ?"
    params: list = [exclude_id]
    if hall_id is not None:
        sql += " AND " + db.MEMBER_SQL
        params.extend([hall_id, hall_id])
    rows = conn.execute(sql + " ORDER BY id", params).fetchall()
    return [dict(r) for r in rows]


RANK_ORDER = {
    "field marshal": -1,
    "general": 0,
    "colonel": 1,
    "major": 2,
    "captain": 3,
    "lieutenant": 4,
    "sergeant": 5,
    "soldier": 6,
}


def _hall_lead_id(conn, hall_id: int) -> Optional[int]:
    """The voice that answers in a hall: its designated lead, else its leader, else its senior officer."""
    rows = [dict(r) for r in conn.execute(
        "SELECT id, rank, is_leader FROM agents WHERE " + db.MEMBER_SQL, (hall_id, hall_id)
    ).fetchall()]
    if not rows:
        return None
    hall = conn.execute("SELECT lead_agent_id FROM halls WHERE id = ?", (hall_id,)).fetchone()
    if hall and hall["lead_agent_id"] in {r["id"] for r in rows}:
        return hall["lead_agent_id"]
    rows.sort(key=lambda r: (
        0 if r.get("is_leader") else 1,
        RANK_ORDER.get((r.get("rank") or "").strip().lower(), 9),
        r["id"],
    ))
    return rows[0]["id"]


async def run_hall(
    message: str,
    hall_id: int,
    channel: str = "dashboard",
    session_id: Optional[int] = None,
) -> dict:
    """Whole hall answers: one reply per agent in the hall, the hall lead first."""
    with db.connect() as conn:
        hall = conn.execute("SELECT * FROM halls WHERE id = ?", (hall_id,)).fetchone()
        rows = [dict(r) for r in conn.execute(
            "SELECT id, name, rank, is_leader FROM agents WHERE " + db.MEMBER_SQL, (hall_id, hall_id)
        ).fetchall()]
        if not rows:
            raise ValueError(f"Hall {hall_id} has no agents")
        lead_id = hall["lead_agent_id"] if hall else None
        conn.execute(
            "INSERT INTO logs (agent_id, session_id, channel, role, content) VALUES (?,?,?,?,?)",
            (None, session_id, channel, "user", message),
        )

    def order(r):
        if lead_id and r["id"] == lead_id:
            return (0, 0, r["id"])
        return (1, RANK_ORDER.get((r.get("rank") or "").strip().lower(), 9), r["id"])

    rows.sort(key=order)
    replies = []
    tokens = 0
    cost = 0.0
    for meta in rows:
        with db.connect() as conn:
            agent = _load_agent(conn, meta["id"])
        if not agent:
            continue
        parts = [agent.get("system_prompt") or f"You are {agent['name']}, role: {agent.get('role') or ''}."]
        if agent.get("personality"):
            parts.append(f"Personality: {agent['personality']}")
        parts.append(
            "The whole hall is answering this message. Reply with your own part only, in your own words, "
            "briefly. Do not speak for anyone else and do not list the other agents."
        )
        try:
            brief = channel_telemetry.agent_brief()
            if brief:
                parts.append(brief)
        except Exception:
            pass
        sys_prompt = "\n\n".join(p for p in parts if p)
        res = await llm_chat(
            dict(agent, system_prompt=sys_prompt),
            [{"role": "user", "content": message}],
            custom_base_url=os.getenv("CUSTOM_BASE_URL", ""),
        )
        text = _strip_directives(res["content"])
        tokens += res.get("tokens", 0)
        cost += res.get("cost_usd", 0.0)
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO logs (agent_id, session_id, channel, role, content) VALUES (?,?,?,?,?)",
                (agent["id"], session_id, channel, "assistant", text),
            )
            conn.execute(
                "INSERT INTO usage (agent_id, provider, model, tokens, cost_usd) VALUES (?,?,?,?,?)",
                (agent["id"], res["provider"], res["model"], res.get("tokens", 0), res.get("cost_usd", 0.0)),
            )
        replies.append({
            "agent": agent["name"],
            "agent_id": agent["id"],
            "reply": text,
            "provider": res["provider"],
            "model": res["model"],
        })

    lead = replies[0] if replies else None
    return {
        "agent": {"id": lead["agent_id"], "name": lead["agent"]} if lead else None,
        "reply": lead["reply"] if lead else "",
        "provider": lead["provider"] if lead else "",
        "model": lead["model"] if lead else "",
        "tokens": tokens,
        "cost_usd": cost,
        "failover_used": False,
        "handoffs": [],
        "saved_memories": [],
        "verification": None,
        "hall_replies": replies,
    }


async def run_turn(
    message: str,
    agent_id: Optional[int] = None,
    hall_id: Optional[int] = None,
    channel: str = "dashboard",
    session_id: Optional[int] = None,
    verify: bool = False,
) -> dict:
    """Execute one orchestrated turn with Unified Memory, Handoffs, and optional Peer Review."""
    with db.connect() as conn:
        if agent_id is None and hall_id is not None:
            agent_id = _hall_lead_id(conn, hall_id)
            if agent_id is None:
                raise ValueError(f"Hall {hall_id} has no agents")
        agent = _load_agent(conn, agent_id)
        if not agent:
            raise ValueError("No agent / leader found")
        specialists = _specialist_roster(conn, agent["id"], hall_id=hall_id)
        conn.execute(
            "INSERT INTO logs (agent_id, session_id, channel, role, content) VALUES (?,?,?,?,?)",
            (agent["id"], session_id, channel, "user", message),
        )

    # 1. Inject Unified Memory + recent conversation context
    ctx = ""
    try:
        ctx = memory.build_context(agent["id"], message, session_id=session_id, limit=8)
    except Exception:
        ctx = ""

    base_sys = agent.get("system_prompt") or f"You are {agent['name']}, role: {agent['role']}."
    parts = [base_sys]
    if agent.get("personality"):
        parts.append(f"Personality: {agent['personality']}")
    parts.append("To save an important fact to Unified Memory, include: [REMEMBER: <fact>]")
    if agent.get("office_token"):
        office_base = os.getenv("OFFICE_BASE_URL", "https://mahmoudaiarmy.pythonanywhere.com")
        parts.append(
            "Office API access: base " + office_base + "/api , header X-Agent-Token: " + agent["office_token"] + "\n"
            "Allowed for you: GET /api/tasks, /api/agents, /api/halls, /api/logs, /api/memory, /api/channel; "
            "POST /api/tasks {title, description, assignee_agent_id} to give work to someone; "
            "PATCH /api/tasks/{id} {status} to move a task (waiting|working|done|failed); "
            "POST /api/logs {content} to report into the room. Nothing else is allowed for you."
        )
    if specialists and (agent.get("is_leader") or hall_id is not None):
        label = "Available specialists in this hall:" if hall_id is not None else "Available specialists:"
        roster = "\n".join(f"- @{s['name']} ({s['role']})" for s in specialists)
        parts.append(
            label + "\n" + roster + "\n"
            "Answer the user yourself first, in your own words, using your own research and thinking.\n"
            "Then decide whether a specialist is genuinely needed. If one is, pick the single best fit from the roster above and hand the work to that one only, with exactly one line:\n"
            "HANDOFF: @AgentName | <subtask>\n"
            "In your visible reply, say in your own words why you picked that specialist, so the person can see the decision.\n"
            "Never list the roster back to the user, never hand off to more than one specialist for one request, and never hand off work you can do yourself.\n"
            "Only these agents exist for this conversation. The HANDOFF line is removed before the user sees your reply."
        )
    if ctx:
        parts.append(ctx)
    try:
        brief = channel_telemetry.agent_brief()
        if brief:
            parts.append(brief)
            with db.connect() as conn:
                conn.execute(
                    "INSERT INTO logs (agent_id, session_id, channel, role, content) VALUES (?,?,?,?,?)",
                    (agent["id"], session_id, channel, "tool",
                     "tool · channel_stats · " + " ".join(brief.split())[:180]),
                )
    except Exception:
        pass

    agent_for_call = dict(agent)
    agent_for_call["system_prompt"] = "\n\n".join(parts)

    # 2. Primary LLM call (with automatic Quota Relay inside llm_chat)
    result = await llm_chat(
        agent_for_call,
        [{"role": "user", "content": message}],
        custom_base_url=os.getenv("CUSTOM_BASE_URL", ""),
    )
    reply_text = result["content"]

    # Persist the leader's own reply before any handoff reply runs, so the chat reads leader first.
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO logs (agent_id, session_id, channel, role, content) VALUES (?,?,?,?,?)",
            (agent["id"], session_id, channel, "assistant", _strip_directives(reply_text)),
        )

    total_tokens = result.get("tokens", 0)
    cost_usd = result.get("cost_usd", estimate_cost_usd(result["provider"], result["model"], total_tokens))

    # 3. Auto-save [REMEMBER: ...] facts into Unified Memory
    saved_memories = []
    for fact in REMEMBER_RE.findall(reply_text):
        fact_clean = fact.strip()
        if fact_clean:
            m = memory.add_memory(
                content=fact_clean,
                scope="global",
                agent_id=agent["id"],
                category="auto",
                tags=f"agent:{agent['name'].lower()}",
                importance=2,
            )
            saved_memories.append(m)

    # 4. Execute HANDOFF: @AgentName | <subtask> directives (chain / fan-out)
    handoffs = []
    for target_name, subtask in HANDOFF_RE.findall(reply_text):
        spec = next((s for s in specialists if s["name"].lower() == target_name.lower()), None)
        if not spec:
            continue
        with db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO tasks (title, description, status, assignee_agent_id) VALUES (?,?,?,?)",
                (subtask.strip()[:120], f"Delegated by {agent['name']}", "working", spec["id"]),
            )
            task_id = cur.lastrowid
            conn.execute(
                "INSERT INTO logs (agent_id, session_id, channel, role, content) VALUES (?,?,?,?,?)",
                (agent["id"], session_id, channel, "system",
                 f"{agent['name']} assigned task #{task_id} to {spec['name']}: {subtask.strip()[:120]}"),
            )
            spec_full = _load_agent(conn, spec["id"])
        spec_res = await llm_chat(
            spec_full,
            [{"role": "user", "content": subtask.strip()}],
            custom_base_url=os.getenv("CUSTOM_BASE_URL", ""),
        )
        with db.connect() as conn:
            conn.execute("UPDATE tasks SET status='done' WHERE id=?", (task_id,))
            conn.execute(
                "INSERT INTO logs (agent_id, session_id, channel, role, content) VALUES (?,?,?,?,?)",
                (spec["id"], session_id, channel, "assistant", spec_res["content"]),
            )
            conn.execute(
                "INSERT INTO usage (agent_id, provider, model, tokens, cost_usd) VALUES (?,?,?,?,?)",
                (spec["id"], spec_res["provider"], spec_res["model"], spec_res.get("tokens", 0), spec_res.get("cost_usd", 0.0)),
            )
        handoffs.append({"agent": spec["name"], "agent_id": spec["id"], "from_id": agent["id"],
                         "task_id": task_id, "reply": _strip_directives(spec_res["content"])})

    # 4b. Strip machine directives so the visible reply is only what the agent said
    reply_text = _strip_directives(reply_text)

    # 5. Optional Cross-Model Peer Verification
    verification = None
    if verify and specialists:
        reviewer_meta = specialists[0]
        with db.connect() as conn:
            reviewer = _load_agent(conn, reviewer_meta["id"])
        rev_prompt = (
            f"Review the following response from {agent['name']} for accuracy, clarity, and safety. "
            f"Reply briefly with APPROVED or concrete corrections:\n\n{reply_text}"
        )
        rev_res = await llm_chat(
            reviewer,
            [{"role": "user", "content": rev_prompt}],
            custom_base_url=os.getenv("CUSTOM_BASE_URL", ""),
        )
        verification = {
            "reviewer": reviewer["name"],
            "provider": rev_res["provider"],
            "model": rev_res["model"],
            "notes": rev_res["content"],
        }

    # 6. Persist primary reply & usage
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO usage (agent_id, provider, model, tokens, cost_usd) VALUES (?,?,?,?,?)",
            (agent["id"], result["provider"], result["model"], total_tokens, cost_usd),
        )
        row = conn.execute("SELECT * FROM agents WHERE id = ?", (agent["id"],)).fetchone()

    return {
        "agent": db.row_to_dict(row),
        "reply": reply_text,
        "provider": result["provider"],
        "model": result["model"],
        "tokens": total_tokens,
        "cost_usd": cost_usd,
        "failover_used": result.get("failover_used", False),
        "handoffs": handoffs,
        "saved_memories": saved_memories,
        "verification": verification,
    }
