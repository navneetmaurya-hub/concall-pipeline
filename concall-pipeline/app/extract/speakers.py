"""Split a transcript into speaker turns and tag Moderator / Management / Analyst."""
from __future__ import annotations

import re
from dataclasses import dataclass

LABEL = re.compile(r"^(?P<name>[A-Z][^:\n]{1,80}?)\s*:\s*(?P<rest>.*)$")
NOT_SPEAKERS = {"note", "disclaimer", "source", "date", "time", "venue", "participants", "subject",
                "management", "email", "website", "tel", "phone", "page"}
MGMT_WORDS = re.compile(
    r"\b(ceo|cfo|coo|cmo|cto|md|managing director|chairman|chairperson|director|president|"
    r"head|vice president|executive|investor relations|company secretary)\b", re.I)
QA_START = re.compile(
    r"(begin|start|open|commence|take|conduct).{0,60}(question|q ?& ?a|floor)|first question|"
    r"question[- ]and[- ]answer session", re.I)


@dataclass
class Turn:
    speaker: str
    role: str  # Moderator | Management | Analyst | Unknown
    section: str  # prepared | qa
    text: str


def _is_label(name: str) -> bool:
    n = name.strip()
    if len(n.split()) > 10 or any(ch.isdigit() for ch in n):
        return False
    return n.lower().rstrip(":") not in NOT_SPEAKERS


def parse_turns(text: str) -> list[Turn]:
    raw: list[list[str]] = []  # [speaker, text]
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = LABEL.match(line)
        if m and _is_label(m.group("name")):
            raw.append([m.group("name").strip(), m.group("rest").strip()])
        elif raw:
            raw[-1][1] += " " + line
        else:
            raw.append(["Unknown", line])

    if len(raw) < 3:  # no recognisable speaker structure
        return [Turn("Unknown", "Unknown", "prepared", text)]

    # --- find where Q&A starts: a Moderator turn announcing it, after >=1 non-moderator turn
    qa_idx = None
    seen_non_mod = False
    for i, (sp, tx) in enumerate(raw):
        is_mod = "moderator" in sp.lower()
        if not is_mod:
            seen_non_mod = True
        elif seen_non_mod and QA_START.search(tx):
            qa_idx = i
            break

    mgmt_names = {sp.lower() for i, (sp, _) in enumerate(raw)
                  if "moderator" not in sp.lower() and (qa_idx is None or i < qa_idx)}
    turns: list[Turn] = []
    for i, (sp, tx) in enumerate(raw):
        in_qa = qa_idx is not None and i >= qa_idx
        low = sp.lower()
        if "moderator" in low:
            role = "Moderator"
        elif MGMT_WORDS.search(sp) or low in mgmt_names:
            role = "Management"
        elif in_qa:
            role = "Analyst"
        else:
            role = "Management"
        turns.append(Turn(sp, role, "qa" if in_qa else "prepared", tx))
    return turns


def render_turns(turns: list[Turn]) -> str:
    return "\n".join(f"[{t.role}] {t.speaker}: {t.text}" for t in turns)
