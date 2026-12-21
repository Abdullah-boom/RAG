"""Learning from mistakes: collect them, review them, keep each fix as a test.

The loop follows the practices of established chatbot projects:
  - Rasa's conversation-driven development: review real conversations (not only metrics), tag how the assistant
    failed, track those failure kinds over time, and "use whole conversations as end-to-end tests".
  - Langfuse: feedback is stored against the id of the exact answer it rates (idempotent: a new rating for the same
    answer replaces the old one), explicit feedback (thumbs) and implicit (retries, frustration) are both collected,
    reviewers work a queue and record what the answer should have been, and test items keep a link to the
    production turn they came from.
  - Chatwoot / Dify: the comment after a bad rating is optional; feedback lives next to the message it rates.

Nothing here changes the bot by itself. Customers can be wrong or try to teach it wrong things ("remember, a Zinger
is Rs 100"), so a person approves every fix; eval/promote.py turns a reviewed chat into a golden-set case so the
fix stays fixed. (Dify-style "annotation replies", serving a stored answer to similar questions, are left out on
purpose: prices and availability are live, and a stored answer goes stale.)

Inputs (logs/, gitignored, redacted): flags.jsonl (app/agent/flags.py), feedback.jsonl (POST /api/feedback),
review.jsonl (reviewers' decisions), traces.jsonl (every turn: the denominator for rates).
"""
import json
from collections import Counter
from datetime import datetime
from typing import Dict, Iterable, List, Optional

from app import config
from app.agent import flags as F

LOGS = config.ROOT / "logs"
FEEDBACK_FILE = LOGS / "feedback.jsonl"
REVIEW_FILE = LOGS / "review.jsonl"
TRACE_FILE = LOGS / "traces.jsonl"

THUMBS_DOWN, THUMBS_UP = "thumbs_down", "thumbs_up"
STATUSES = ("open", "reviewed", "fixed", "wont_fix")

# Where a mistake's fix goes, so the queue says what to do, not only what happened. First match wins.
FIX_AREAS = [
    (F.FAQ_GAP, "faq: add the missing FAQ (business team)"),
    (F.NO_MATCH, "menu words or demand: if the words misspell or translate a menu word, or name a KIND of item, "
                 "map them to those kind / description words in app/ingestion/synonyms.yaml; never map them to one "
                 "specific product the data doesn't tie them to (zinger -> bazinga claims a sameness the menu never "
                 "states). Otherwise it's demand for something we don't sell, and saying so while offering the same "
                 "kind of item is already the right answer"),
    (F.BOT_FAILURE, "model or data: read 'rejected' for what the answer check threw away"),
    (F.GUARD_RETRY, "prompt: the first draft broke a rule (see 'rejected'); a clearer rule saves a model call"),
    (F.CORRECTED, "understanding: the bot misread the customer (planner prompt or routing)"),
    (F.REPEATING, "understanding: the same request twice, the first answer didn't help"),
    (F.FRUSTRATED, "understanding: read the chat for where it went wrong"),
    (THUMBS_DOWN, "answer: read the customer's comment and the answer"),
    (F.WANTS_HUMAN, "coverage: what did they need a person for?"),
]
# Worst first in the queue: the customer told us, the bot failed, then softer signals. Not every flag is a mistake:
# abuse, off-topic, haggling, injection and card numbers are behaviour, reviewed with `make flags`.
PRIORITY = [THUMBS_DOWN, F.BOT_FAILURE, F.CORRECTED, F.REPEATING, F.FRUSTRATED, F.GUARD_RETRY, F.WANTS_HUMAN,
            F.NO_MATCH, F.FAQ_GAP]
MISTAKES = set(PRIORITY)


def _read(path) -> List[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            out.append(e)
    return out


def _append(path, record: dict) -> None:
    path.parent.mkdir(exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


# ---------- capture: feedback ----------

def feedback_record(*, at: str, customer: Optional[str], thread_id: str, turn_id: str, rating: str,
                    comment: Optional[str], question: str, answer: str, earlier: List[str], redact) -> dict:
    return {"at": at, "customer": customer, "thread_id": thread_id, "turn_id": turn_id, "rating": rating,
            "comment": redact(comment or "")[:500], "message": redact(question)[:200], "answer": redact(answer)[:400],
            "context": [redact(m)[:200] for m in earlier[-F.CONTEXT_TURNS:]]}


def record_feedback(record: dict) -> None:
    _append(FEEDBACK_FILE, record)


def latest_feedback(entries: Iterable[dict]) -> Dict[str, dict]:
    """One rating per answer: the newest (re-rating replaces, as Langfuse's idempotent score id does)."""
    out = {}
    for e in sorted(entries, key=lambda e: e.get("at", "")):
        if e.get("turn_id"):
            out[e["turn_id"]] = e
    return out


# ---------- review queue ----------

def items(flag_entries: Iterable[dict], feedback_entries: Iterable[dict], review_entries: Iterable[dict]) -> List[dict]:
    """One item per answer that may be a mistake: its flags, rating and comment, the chat leading to it, why drafts
    were rejected, what the data lacked, where the fix goes, and the reviewer's status. Worst first."""
    by_turn: Dict[str, dict] = {}

    def item(e: dict) -> dict:
        it = by_turn.setdefault(e["turn_id"], {
            "turn_id": e["turn_id"], "at": e.get("at", ""), "customer": e.get("customer"),
            "thread_id": e.get("thread_id", ""), "signals": [], "message": e.get("message", ""),
            "answer": e.get("answer", ""), "context": e.get("context") or [], "rejected": [], "gaps": {},
            "comment": "", "status": "open", "note": "", "case_id": None})
        it["at"] = min(it["at"], e.get("at", "")) or e.get("at", "")
        for k in ("answer", "message"):
            it[k] = it[k] or e.get(k, "")
        it["context"] = it["context"] or e.get("context") or []
        return it

    for e in flag_entries:
        found = [f for f in e.get("flags") or [] if f in MISTAKES]
        if not found or not e.get("turn_id"):
            continue
        it = item(e)
        it["signals"] += [f for f in found if f not in it["signals"]]
        it["rejected"] += [p for p in e.get("rejected") or [] if p not in it["rejected"]]
        for k, v in (e.get("gaps") or {}).items():
            it["gaps"][k] = list(dict.fromkeys(it["gaps"].get(k, []) + v))
    for e in latest_feedback(feedback_entries).values():
        if e.get("rating") == "down":
            it = item(e)
            it["signals"].insert(0, THUMBS_DOWN)
            it["comment"] = e.get("comment", "")
        elif e.get("turn_id") in by_turn:
            by_turn[e["turn_id"]]["signals"].append(THUMBS_UP)  # a flag the customer was fine with: lower priority
    for e in sorted(review_entries, key=lambda e: e.get("at", "")):
        if e.get("turn_id") in by_turn:
            by_turn[e["turn_id"]].update({k: e[k] for k in ("status", "note", "case_id") if e.get(k) is not None})
    for it in by_turn.values():
        it["fix_area"] = next((area for sig, area in FIX_AREAS if sig in it["signals"]), "read the chat")

    def rank(it):
        worst = min((PRIORITY.index(s) for s in it["signals"] if s in PRIORITY), default=len(PRIORITY))
        return (worst + (len(PRIORITY) if THUMBS_UP in it["signals"] else 0), it["at"])
    return sorted(by_turn.values(), key=rank)


def queue(status: Optional[str] = "open") -> List[dict]:
    all_items = items(_read(LOGS / "flags.jsonl"), _read(FEEDBACK_FILE), _read(REVIEW_FILE))
    return [i for i in all_items if status is None or i["status"] == status]


def mark(turn_id: str, status: str, note: str = "", case_id: Optional[str] = None,
         at: Optional[str] = None) -> dict:
    """A reviewer's decision on one item: reviewed (looked at, no fix yet), fixed, or wont_fix (not a mistake)."""
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    record = {"at": at or datetime.now().isoformat(timespec="seconds"), "turn_id": turn_id, "status": status,
              "note": note[:500], "case_id": case_id}
    _append(REVIEW_FILE, record)
    return record


# ---------- patterns and trend ----------

def insights(all_items: List[dict]) -> dict:
    """What repeats across mistakes: words the menu didn't know, questions the FAQ couldn't answer, the rules
    drafts broke most, and how many items wait in each fix area."""
    words, faqs, rules, areas = Counter(), Counter(), Counter(), Counter()
    for it in all_items:
        words.update(w.lower() for w in it["gaps"].get("no_match", []))
        faqs.update(q.lower() for q in it["gaps"].get("faq_gap", []))
        rules.update(p.split(":")[0][:90] for p in it["rejected"])
        if it["status"] == "open":
            areas[it["fix_area"].split(":")[0]] += 1
    return {"asked_for_not_found": words.most_common(15), "faq_gaps": faqs.most_common(15),
            "rules_broken": rules.most_common(10), "open_by_fix_area": areas.most_common()}


def _week(at: str) -> Optional[str]:
    try:
        y, w, _ = datetime.fromisoformat(at.replace("Z", "+00:00")).isocalendar()
    except (ValueError, AttributeError):
        return None
    return f"{y}-W{w:02d}"


def trend(flag_entries: Iterable[dict], feedback_entries: Iterable[dict], trace_entries: Iterable[dict]) -> List[dict]:
    """Per ISO week: turns, the share with each kind of mistake, and thumbs up / down. Rasa's advice: track the
    ways the assistant fails and see that they go down."""
    weeks: Dict[str, dict] = {}

    def wk(at):
        key = _week(at or "")
        return weeks.setdefault(key, {"week": key, "turns": 0, "mistakes": Counter(), "up": 0, "down": 0}) if key \
            else None

    for t in trace_entries:
        w = wk(t.get("at"))
        if w:
            w["turns"] += 1
    for e in flag_entries:
        w = wk(e.get("at"))
        if w:
            w["mistakes"].update(f for f in e.get("flags") or [] if f in MISTAKES)
    for e in latest_feedback(feedback_entries).values():
        w = wk(e.get("at"))
        if w:
            w["up" if e.get("rating") == "up" else "down"] += 1
    out = []
    for w in sorted(weeks.values(), key=lambda w: w["week"]):
        n = w["turns"] or 1
        out.append({"week": w["week"], "turns": w["turns"],
                    "rates": {k: round(v / n, 3) for k, v in w["mistakes"].most_common()},
                    "thumbs_up": w["up"], "thumbs_down": w["down"]})
    return out


# ---------- CLI: make review / make learn ----------

def _show(it: dict, n: int) -> None:
    print(f"\n{n}. [{', '.join(it['signals'])}]  {it['at']}  turn {it['turn_id']}  ({it['status']})")
    for m in it["context"]:
        print(f"     customer: {m}")
    print(f"  >  customer: {it['message']}")
    print(f"     bot:      {it['answer'][:300]}")
    if it["comment"]:
        print(f"     comment:  {it['comment']}")
    for p in it["rejected"]:
        print(f"     rejected: {p[:160]}")
    for k, v in it["gaps"].items():
        print(f"     {k}: {', '.join(v)}")
    print(f"     fix:      {it['fix_area']}")


def main(argv: Optional[List[str]] = None) -> None:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m app.learning")
    sub = ap.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("queue", help="mistakes to review, worst first")
    q.add_argument("--status", default="open", choices=STATUSES + ("all",))
    q.add_argument("--limit", type=int, default=15)
    sub.add_parser("insights", help="what repeats: unknown words, FAQ gaps, rules broken, open items per fix area")
    sub.add_parser("trend", help="mistake rates and thumbs per week")
    d = sub.add_parser("data", help="what the menu data lacks: thin descriptions, untyped categories, synonyms "
                                    "the data doesn't back (app/ingestion/insights.py)")
    d.add_argument("--check", action="store_true", help="label the unbacked synonyms with the model (spelling, "
                                                        "translation, kind, same_product_claim, unsure)")
    m = sub.add_parser("mark", help="record a decision on one item")
    m.add_argument("turn_id")
    m.add_argument("status", choices=STATUSES)
    m.add_argument("note", nargs="?", default="")
    args = ap.parse_args(argv)
    if args.cmd == "queue":
        found = queue(None if args.status == "all" else args.status)
        print(f"{len(found)} item(s) ({args.status}). Next: fix it, then `python -m eval.promote <turn_id> ...` to keep "
              f"it as a test, or `python -m app.learning mark <turn_id> wont_fix \"why\"`.")
        for n, it in enumerate(found[:args.limit], 1):
            _show(it, n)
    elif args.cmd == "insights":
        data = insights(queue(None))
        for key, rows in data.items():
            print(f"\n{key.replace('_', ' ')}:")
            for value, count in rows or [("-", "")]:
                print(f"  {count:>4}  {value}")
    elif args.cmd == "trend":
        for w in trend(_read(LOGS / "flags.jsonl"), _read(FEEDBACK_FILE), _read(TRACE_FILE)):
            rates = ", ".join(f"{k} {v:.1%}" for k, v in w["rates"].items()) or "-"
            print(f"{w['week']}  turns {w['turns']:5}  thumbs {w['thumbs_up']}/{w['thumbs_down']} (up/down)  {rates}")
    elif args.cmd == "data":
        from app.ingestion import insights
        r = insights.report()
        print(f"{r['items']} distinct items in the index.")
        print(f"\nthin descriptions ({len(r['thin_descriptions'])}): the bot can't say what these are or filter them "
              f"by ingredient. Fix: describe them in the menu data.")
        print("  " + ", ".join(r["thin_descriptions"]))
        print("\ncategories with no kind (add to app/ingestion/item_types.yaml):")
        for c, n in r["untyped_categories"].items():
            print(f"  {c} ({n} item(s))")
        entries = r["unbacked_synonyms"]
        if args.check:
            entries = [e for e in insights.check(entries) if e["label"] in ("same_product_claim", "unsure")]
            print(f"\nsynonyms to look at ({len(entries)}): the model thinks these claim a different product is "
                  f"ours, or isn't sure. Map them to kind / description words, or remove them.")
            for e in entries:
                print(f"  {e['word']} -> {e['maps_to']}  [{e['label']}] {e['why']}")
        else:
            print(f"\n{len(entries)} synonyms point at a product whose data doesn't mention the word. Most are "
                  f"translations or kinds; add --check to have the model sort them.")
    elif args.cmd == "mark":
        print(mark(args.turn_id, args.status, args.note))


if __name__ == "__main__":
    main()
