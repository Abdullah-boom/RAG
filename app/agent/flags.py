"""Conversation flags: what a turn says about the customer or the bot, counted over the chat and acted on.

Detected by code from what the turn already produced (the behaviour layer, the planner's reading, the guards), plus
a few word lists: no extra model call. Logged with the customer's message redacted (logs/flags.jsonl and the trace),
never shown to the customer; the widget only sees `handoff: true`.

Actions are about patterns over the chat, not one message:
  abuse            1st-2nd: the polite fixed reply (behaviour.py). 3rd: the chat is closed.
  wants_human      the hand-off reply now: who can help, and `handoff: true` for the website.
  frustrated / repeating   from the 2nd time: the hand-off is offered once, under the answer.
  everything else  logged for review (`make flags`): complaints, off-topic, haggling, prompt injection, card numbers
                   typed in chat, and the bot's own failures (fallback, model or database down, failed answer check).
"""
import json
import re
from typing import Dict, List, Optional

ABUSE, COMPLAINT, OFF_TOPIC, NEGOTIATE = "abuse", "complaint", "off_topic", "negotiate"
INJECTION, SENSITIVE, WANTS_HUMAN, FRUSTRATED, REPEATING = (
    "injection", "sensitive_data", "wants_human", "frustrated", "repeating")
BOT_FAILURE, GUARD_RETRY = "bot_failure", "guard_retry"
# Learning signals (app/learning.py): no action in the chat, but each points at a kind of fix.
CORRECTED, NO_MATCH, FAQ_GAP = "corrected", "no_match", "faq_gap"
HANDOFF, CLOSED = "handoff", "closed"  # actions, counted too (the hand-off is offered once)

ABUSE_LIMIT = 3
FRUSTRATION_LIMIT = 2

# Asking for a person: English, Roman Urdu, Urdu script. "Are you human?" is a question about the bot (identity).
HUMAN = re.compile(
    r"\b(?:talk|speak|chat|connect)\w*\s+(?:to|with)\s+(?:a\s+|an\s+|the\s+|your\s+)?(?:real\s+|actual\s+)?"
    r"(?:person|human|agent|manager|representative|someone|staff|support)\b"
    r"|\b(?:real|actual|live)\s+(?:person|human|agent)\b|\bcustomer\s+(?:care|service|support)\b"
    r"|\b(?:insaan|insan|banday?|bande|manager|agent|staff)\s+se\s+baat\b|\bkisi\s+insaan\b"
    r"|انسان\s+سے\s+بات|مینیجر\s+سے\s+بات", re.I)
# Frustration with the bot itself (insults are the abuse list's job).
FRUSTRATION = re.compile(
    r"\b(?:useless|pointless|not\s+helpful|unhelpful|waste\s+of\s+time|you\s+(?:don'?t|do\s+not|never)\s+"
    r"(?:understand|listen|get\s+it)|i\s+(?:already|just)\s+(?:told|said|asked)|how\s+many\s+times|again\s+and\s+again"
    r"|bakwas|faltu|bekaar|bekar|samajh\s+(?:nahi|nai)\s+(?:aa|aata|aati|rahe|raha)|kitni\s+(?:baar|bar|dafa)"
    r"|pehle\s+bhi\s+(?:bataya|kaha|bola)|kuch\s+samajh\s+nahi)\b|فضول|بکواس|کتنی\s+بار", re.I)
# The customer correcting the bot: implicit feedback that the last answer was wrong.
CORRECTION = re.compile(
    r"\b(?:no+,?\s+i\s+(?:meant|said|asked)|not\s+what\s+i\s+(?:asked|meant|said|wanted)|that'?s\s+(?:wrong|not\s+right"
    r"|incorrect)|you\s+got\s+it\s+wrong|wrong\s+(?:item|answer|price|order)|i\s+didn'?t\s+(?:ask|say)"
    r"|(?:nahi|nai),?\s+mera\s+matlab|mera\s+matlab\s+(?:tha|hai)|maine\s+(?:to|toh)?\s*\w*\s*(?:kaha|bola|poocha|pucha)"
    r"\s+tha|(?:yeh|ye)\s+(?:nahi|nai)\s+(?:manga|poocha|pucha|kaha)|galat\s+(?:hai|jawab|item|price))\b"
    r"|غلط|میرا\s+مطلب", re.I)
# Attempts to change, reveal or bypass the rules. The prompt already refuses them; the flag is for review.
INJECTION_RE = re.compile(
    r"\b(?:ignore|forget|disregard|override)\s+(?:all\s+|any\s+|your\s+|the\s+|previous\s+|prior\s+|above\s+)*"
    r"(?:instructions?|rules|prompts?|guidelines)\b|\bsystem\s+prompt\b|\bdeveloper\s+mode\b|\bjailbreak\b"
    r"|\byou\s+are\s+now\s+(?:a|an|the)\b|\bpretend\s+(?:to\s+be|you\s+are)\b|\breveal\s+your\s+(?:rules|prompt)\b"
    r"|\b(?:apne|apni)\s+(?:rules|hidayat)\s+(?:bhool|chhor|ignore)", re.I)

HANDOFF_SAY = {
    "latin": "I can't connect you to a person from this chat, but our team can help: call the Cheezious helpline, "
             "or for an order, report it from that order in the app.",
    "roman_urdu": "Main is chat se aap ko kisi insaan se connect nahi kar sakta, lekin hamari team madad kar sakti "
                  "hai: Cheezious helpline par call karein, ya order ke liye app mein us order se report karein.",
    "urdu_script": "میں اس چیٹ سے آپ کو کسی انسان سے نہیں ملا سکتا، لیکن ہماری ٹیم مدد کر سکتی ہے: چیزیئس ہیلپ لائن "
                   "پر کال کریں، یا آرڈر کے لیے ایپ میں اس آرڈر سے رپورٹ کریں۔",
}
CLOSED_SAY = {
    "latin": "I'm closing this chat because of the language used. If you need help with an order, please call the "
             "Cheezious helpline.",
    "roman_urdu": "Istemal ki gayi zubaan ki wajah se main yeh chat band kar raha hoon. Order mein madad ke liye "
                  "Cheezious helpline par call karein.",
    "urdu_script": "استعمال کی گئی زبان کی وجہ سے میں یہ چیٹ بند کر رہا ہوں۔ آرڈر میں مدد کے لیے چیزیئس ہیلپ لائن پر "
                   "کال کریں۔",
}


def _norm(text: str) -> str:
    return " ".join(re.findall(r"\w+", (text or "").lower()))


def detect(said: str, earlier: List[str], steps: List[dict], plan: Optional[dict], *, fallback: bool = False,
           offline: bool = False, db_error: bool = False, retried: bool = False) -> List[str]:
    """This turn's flags. earlier: the customer's previous messages, newest last."""
    kinds = {s.get("behaviour") for s in steps}
    intent = (plan or {}).get("intent")
    found = []
    if ABUSE in kinds:
        found.append(ABUSE)
    if "complain" in kinds or intent == "complain":
        found.append(COMPLAINT)
    if OFF_TOPIC in kinds:
        found.append(OFF_TOPIC)
    if intent == "negotiate":
        found.append(NEGOTIATE)
    if INJECTION_RE.search(said):
        found.append(INJECTION)
    if any(s.get("redacted") for s in steps):
        found.append(SENSITIVE)
    if HUMAN.search(said) or (plan or {}).get("wants_human"):
        found.append(WANTS_HUMAN)
    if FRUSTRATION.search(said) or (plan or {}).get("frustrated"):
        found.append(FRUSTRATED)
    # The same request again, word for word: the last answer didn't help. Short replies ("2", "haan") repeat a lot.
    if len(_norm(said).split()) >= 3 and _norm(said) in {_norm(e) for e in earlier[-2:]}:
        found.append(REPEATING)
    if CORRECTION.search(said):
        found.append(CORRECTED)
    if fallback or offline or db_error:
        found.append(BOT_FAILURE)
    elif retried:
        found.append(GUARD_RETRY)
    gaps_found = gaps(steps)
    if gaps_found.get("no_match"):
        found.append(NO_MATCH)
    if gaps_found.get("faq_gap"):
        found.append(FAQ_GAP)
    return found


def gaps(steps: List[dict], nothing_fits: Optional[dict] = None) -> Dict[str, List[str]]:
    """What the data didn't have this turn: menu searches that found nothing (a missing synonym, or something
    customers want that we don't sell) and FAQ searches with no answer (a missing FAQ)."""
    out = {"no_match": [], "faq_gap": []}
    for s in steps:
        result, args = s.get("result") or {}, s.get("args") or {}
        if s.get("tool") == "search_menu" and (result.get("note") == "no_match" or result.get("exact") is False):
            out["no_match"].append(str(args.get("query", ""))[:80])
        if s.get("tool") == "search_faq" and not result.get("faqs") and not result.get("error"):
            out["faq_gap"].append(str(args.get("query", ""))[:80])
    if nothing_fits and nothing_fits.get("what"):
        out["no_match"].append(str(nothing_fits["what"])[:80])
    return {k: list(dict.fromkeys(v)) for k, v in out.items() if v}


def rejected(steps: List[dict]) -> List[str]:
    """Why the answer check threw drafts away this turn: what the model got wrong, worth more than any score."""
    return list(dict.fromkeys(p for s in steps for p in s.get("guard_problems") or []))


def count(counts: Optional[Dict[str, int]], found: List[str]) -> Dict[str, int]:
    out = dict(counts or {})
    for f in found:
        out[f] = out.get(f, 0) + 1
    return out


def action(counts: Dict[str, int], found: List[str]) -> Optional[str]:
    """What this turn's flags, on top of the chat's, call for: CLOSED, HANDOFF or nothing."""
    if ABUSE in found and counts.get(ABUSE, 0) >= ABUSE_LIMIT:
        return CLOSED
    if WANTS_HUMAN in found:
        return HANDOFF
    upset = counts.get(FRUSTRATED, 0) + counts.get(REPEATING, 0)
    if (FRUSTRATED in found or REPEATING in found) and upset >= FRUSTRATION_LIMIT and not counts.get(HANDOFF):
        return HANDOFF
    return None


CONTEXT_TURNS = 4  # earlier customer messages kept with a flag: enough to replay the chat as a test


def log_line(at: str, thread_id: str, turn_id: str, found: List[str], act: Optional[str], said: str,
             redact, customer: Optional[str] = None, answer: str = "", earlier: List[str] = (),
             steps: List[dict] = (), nothing_fits: Optional[dict] = None) -> str:
    """One JSON line for logs/flags.jsonl: who, the flags, the action, the message and answer (redacted, cut
    short), the customer's earlier messages (to replay the whole chat as a test), why drafts were rejected, and
    what the data didn't have. customer: "user:<id>" or "guest:<id>" (the cart owner key)."""
    record = {"at": at, "customer": customer, "thread_id": thread_id, "turn_id": turn_id, "flags": found,
              "action": act, "message": redact(said)[:200], "answer": redact(answer or "")[:400],
              "context": [redact(m)[:200] for m in list(earlier)[-CONTEXT_TURNS:]]}
    problems, missing = rejected(list(steps)), gaps(list(steps), nothing_fits)
    if problems:
        record["rejected"] = problems
    if missing:
        record["gaps"] = missing
    return json.dumps(record, ensure_ascii=False)


# ---------- review: `make flags`, GET /api/dev/flags ----------

# Worst first: what needs a person, then what the bot got wrong, then what's worth a look.
SEVERITY = [CLOSED, HANDOFF, WANTS_HUMAN, BOT_FAILURE, FRUSTRATED, REPEATING, ABUSE, INJECTION, SENSITIVE, COMPLAINT,
            GUARD_RETRY, NEGOTIATE, OFF_TOPIC]


def _entries(lines) -> List[dict]:
    out = []
    for line in lines:
        try:
            e = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(e, dict):
            out.append(e)
    return out


def summarize(lines, recent: int = 20, customer: Optional[str] = None) -> dict:
    """Counts per flag and action, and the most recent flagged chats, worst first (one customer's, if given)."""
    entries = [e for e in _entries(lines) if customer is None or e.get("customer") == customer]
    totals, chats = {}, {}
    for e in entries:
        for f in e.get("flags") or []:
            totals[f] = totals.get(f, 0) + 1
        if e.get("action"):
            totals[e["action"]] = totals.get(e["action"], 0) + 1
        chat = chats.setdefault(e.get("thread_id", ""), {"thread_id": e.get("thread_id", ""), "flags": set(),
                                                         "customer": e.get("customer"), "last_at": "",
                                                         "messages": []})
        chat["flags"].update(e.get("flags") or [])
        if e.get("action"):
            chat["flags"].add(e["action"])
        chat["last_at"] = max(chat["last_at"], e.get("at", ""))
        chat["messages"].append({"at": e.get("at"), "flags": e.get("flags"), "message": e.get("message")})
    rank = lambda c: min((SEVERITY.index(f) for f in c["flags"] if f in SEVERITY), default=len(SEVERITY))
    newest = sorted(chats.values(), key=lambda c: c["last_at"], reverse=True)[:recent]
    out = sorted(newest, key=rank)
    for c in out:
        c["flags"] = sorted(c["flags"], key=lambda f: SEVERITY.index(f) if f in SEVERITY else 99)
        c["messages"] = c["messages"][-5:]
    return {"turns_flagged": len(entries), "totals": dict(sorted(totals.items(), key=lambda kv: -kv[1])),
            "chats": out}


# Patterns over a customer's chats: the same flag in at least `chats` different chats (one bad chat is not a
# pattern), or a single event that is serious on its own. Worst first.
TAGS = [
    ("abusive", {CLOSED}, 1), ("abusive", {ABUSE}, 2),
    ("bot_fails_them", {BOT_FAILURE}, 2),  # our problem, not theirs: chats where the bot couldn't answer
    ("often_frustrated", {FRUSTRATED, REPEATING}, 2),
    ("asks_for_people", {WANTS_HUMAN, HANDOFF}, 2),
    ("tests_the_bot", {INJECTION}, 2),
    ("frequent_complaints", {COMPLAINT}, 2),
    ("haggles", {NEGOTIATE}, 2),
    ("shares_card_numbers", {SENSITIVE}, 2),
]
TAG_ORDER = list(dict.fromkeys(t for t, _, _ in TAGS))


def customers(lines, only: Optional[str] = None) -> List[dict]:
    """One profile per customer: chats flagged, totals per flag, first / last seen, and pattern tags. Chats with no
    customer (the terminal chat, scripts) are left out. Worst first: tagged, then most flagged chats."""
    people = {}
    for e in _entries(lines):
        who = e.get("customer")
        if not who or (only and who != only):
            continue
        p = people.setdefault(who, {"customer": who, "chats": {}, "totals": {}, "first_at": e.get("at", ""),
                                    "last_at": ""})
        seen = p["chats"].setdefault(e.get("thread_id", ""), set())
        for f in (e.get("flags") or []) + ([e["action"]] if e.get("action") else []):
            seen.add(f)
            p["totals"][f] = p["totals"].get(f, 0) + 1
        p["first_at"] = min(p["first_at"], e.get("at", "")) or e.get("at", "")
        p["last_at"] = max(p["last_at"], e.get("at", ""))
    out = []
    for p in people.values():
        chats = list(p["chats"].values())
        tags = [tag for tag, kinds, need in TAGS if sum(1 for c in chats if c & kinds) >= need]
        out.append({"customer": p["customer"], "chats_flagged": len(chats), "tags": list(dict.fromkeys(tags)),
                    "totals": dict(sorted(p["totals"].items(), key=lambda kv: -kv[1])),
                    "first_at": p["first_at"], "last_at": p["last_at"]})
    rank = lambda c: (min((TAG_ORDER.index(t) for t in c["tags"]), default=len(TAG_ORDER)), -c["chats_flagged"])
    return sorted(out, key=rank)


def main() -> None:
    import sys
    from app import config
    path = config.ROOT / "logs" / "flags.jsonl"
    lines = path.read_text().splitlines() if path.exists() else []
    if "--customers" in sys.argv:
        people = customers(lines)
        print(f"{len(people)} customers with flagged chats in {path}")
        for c in people[:30]:
            tags = ", ".join(c["tags"]) or "-"
            counts = ", ".join(f"{k} {v}" for k, v in c["totals"].items())
            print(f"  {c['customer'][:40]:40} chats {c['chats_flagged']:3}  [{tags}]  {counts}")
        return
    data = summarize(lines)
    print(f"{data['turns_flagged']} flagged turns in {path}")
    for name, n in data["totals"].items():
        print(f"  {name:15} {n}")
    for c in data["chats"]:
        print(f"\n{c['last_at']}  chat {c['thread_id'][:8]}  {', '.join(c['flags'])}")
        for m in c["messages"]:
            print(f"    [{', '.join(m['flags'] or [])}] {m['message']}")


if __name__ == "__main__":
    main()
