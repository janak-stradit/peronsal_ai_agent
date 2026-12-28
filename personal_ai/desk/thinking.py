"""Thinking tools: argue against me, look back from later, and what to stop doing. They use notes from one space only."""
from __future__ import annotations

from ..db import query, query_one
from . import meetings, store
from .store import Desk, _id, _one, _text

COMMON = ("Write plainly and briefly, to the person, as \"you\". Use markdown with the exact headings given. Don't invent facts, numbers, "
          "names or sources; when you assume something, say that it is an assumption. The decision stays theirs.")
TOOLS = {
    "contrarian": ("Argue against me", "What are you planning, and why do you think it's right?",
                   "You are a respectful sceptic. Make the strongest honest case against the plan, not a list of quibbles. Headings: "
                   "## The case against, ## Weakest assumptions, ## Questions you'll be asked (five, hardest first), ## What would change my mind."),
    "regret": ("Look back from later", "Which decision are you facing? Mention the options.",
               "Help someone decide by imagining they look back. For each option say what they might regret in 10 days, 10 months and 10 years. "
               "Headings: ## Looking back, ## What can be undone and what can't, ## The option you'd likely regret least, ## A small first step."),
    "stop": ("What to stop doing", "What takes your time at the moment, and what matters most?",
             "Find work to drop, delegate or automate, using what they say plus their open promises and recent meetings. Suggest at most five, each "
             "with the reason and what it is based on. Headings: ## Drop, ## Delegate, ## Automate, ## Keep, because it matters."),
}


def material(d: Desk, tool: str, question: str) -> str:
    notes = "\n".join(f"- {m['kind']}{' ' + m['name'] if m['name'] else ''}: {m['body'][:300]}" for m in store.memories(d)[:40])
    more = ""
    if tool == "stop":
        open_ = "\n".join(f"- {p['what']}{', due ' + p['due_on'].isoformat() if p['due_on'] else ''}" for p in store.promises(d)[:40] if not p["owed_by"])
        met = "\n".join(f"- {m['held_on']}: {m['title']}" for m in meetings.everything(d)[:30])
        more = f"\n\n<open_promises>\n{open_ or 'none'}\n</open_promises>\n\n<meetings>\n{met or 'none'}\n</meetings>"
    return f"<question>\n{question}\n</question>\n\n<notes>\n{notes or 'none'}\n</notes>{more}"


def save(d: Desk, space_id, tool: str, question: str, answer: str) -> dict:
    return query_one(d.conn, "INSERT INTO desk.thoughts (space_id, tool, question, answer) VALUES (%s, %s, %s, %s) RETURNING id",
                     (d.space(space_id)["id"], tool, _text(question, 6000), answer[:20000]))


def everything(d: Desk) -> list[dict]:
    return query(d.conn, "SELECT * FROM desk.thoughts ORDER BY created_at DESC LIMIT 50")


def rate(d: Desk, thought_id, useful: bool) -> None:
    _one(query_one(d.conn, "UPDATE desk.thoughts SET useful = %s WHERE id = %s RETURNING id", (useful, _id(thought_id))))


def delete(d: Desk, thought_id) -> None:
    _one(query_one(d.conn, "DELETE FROM desk.thoughts WHERE id = %s RETURNING id", (_id(thought_id),)))
