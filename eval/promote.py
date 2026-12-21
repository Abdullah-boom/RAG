"""Turn a reviewed mistake into a golden-set case, so the fix stays fixed.

Rasa's conversation-driven development: "use whole conversations as end-to-end tests". The case replays the
customer's own messages from that chat (as logged: redacted, the last few turns), with the expectations the reviewer
gives, and keeps `source_turn_id` (as Langfuse dataset items keep `source_trace_id`) so it can be traced back.
The review item is then marked fixed with the new case id.

  python -m eval.promote <turn_id> --mentions-any "Rs 3000" --tools search_menu
  python -m eval.promote <turn_id> --forbid "I'm doing great" --note "a question got the small-talk reply"
  python -m eval.promote <turn_id> --dry-run ...     # print the case, write nothing

At least one expectation is required: a case that expects nothing proves nothing (every case is also checked for
ungrounded prices). Read the printed messages before saving: redaction catches emails and phone numbers, not names.
"""
import argparse
import re
import sys

import yaml

from app import learning
from app.agent.guards import detect_language
from eval.build_golden_set import BRANCHES

GOLDEN = learning.config.ROOT / "eval" / "golden_set.yaml"
LANGS = {"latin": "en", "roman_urdu": "roman_urdu", "urdu_script": "urdu", "mixed": "roman_urdu"}
LIST_EXPECTS = {"tools": "tools", "tools_any": "tools_any", "mentions_any": "mentions_any",
                "mentions_all": "mentions_all", "forbid": "forbid", "items": "items", "items_any": "items_any"}
FLAG_EXPECTS = ("not_found", "no_amounts", "refusal", "unsure")


def _split(value: str):
    return [v.strip() for v in value.split(",") if v.strip()]


def build_case(item: dict, expect: dict, case_id: str, branch: str, note: str = "") -> dict:
    messages = [m for m in item["context"] + [item["message"]] if m]
    case = {"id": case_id, "category": "learned", "lang": LANGS.get(detect_language(item["message"]), "en"),
            "branch": branch, "user": "guest", "messages": messages, "expect": expect,
            "source_turn_id": item["turn_id"], "learned_from": ", ".join(item["signals"])}
    if note:
        case["note"] = note[:300]
    return case


def next_id(cases) -> str:
    nums = [int(m.group(1)) for c in cases or [] for m in [re.fullmatch(r"learned-(\d+)", str(c.get("id")))] if m]
    return f"learned-{(max(nums) + 1 if nums else 1):03d}"


def branch_of(item: dict, given: str = None) -> str:
    if given:
        return given
    branch_id = (item.get("thread_id") or "").split(":")[0]
    return next((alias for alias, bid in BRANCHES.items() if bid == branch_id), "gulberg")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.promote", description=__doc__.split("\n\n")[0])
    ap.add_argument("turn_id")
    for name in LIST_EXPECTS:
        ap.add_argument(f"--{name.replace('_', '-')}", help="comma-separated")
    for name in FLAG_EXPECTS:
        ap.add_argument(f"--{name.replace('_', '-')}", action="store_true")
    ap.add_argument("--max-price", type=int)
    ap.add_argument("--branch", choices=sorted(BRANCHES), help="default: the chat's branch, else gulberg")
    ap.add_argument("--note", default="", help="what went wrong, for whoever reads the case later")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    item = next((i for i in learning.queue(None) if i["turn_id"] == args.turn_id), None)
    if item is None:
        print(f"no review item with turn id {args.turn_id} (see `make review`)", file=sys.stderr)
        return 1
    expect = {key: _split(getattr(args, name)) for name, key in LIST_EXPECTS.items() if getattr(args, name)}
    expect.update({name: True for name in FLAG_EXPECTS if getattr(args, name)})
    if args.max_price:
        expect["max_price"] = args.max_price
    if not expect:
        print("give at least one expectation (--mentions-any, --forbid, --tools, --not-found, ...)", file=sys.stderr)
        return 2
    cases = yaml.safe_load(GOLDEN.read_text()) or []
    case = build_case(item, expect, next_id(cases), branch_of(item, args.branch), args.note)
    text = yaml.safe_dump([case], allow_unicode=True, sort_keys=False)
    print(text)
    if args.dry_run:
        return 0
    with GOLDEN.open("a") as f:
        f.write(f"# Learned from a reviewed mistake ({item['at']}): {', '.join(item['signals'])}\n{text}")
    learning.mark(item["turn_id"], "fixed", args.note or f"kept as {case['id']}", case_id=case["id"])
    print(f"added {case['id']} to {GOLDEN.name}; run it: .venv/bin/python -m eval.run_eval e2e --ids {case['id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
