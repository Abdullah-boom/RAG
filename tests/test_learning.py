"""Learning from mistakes (app/learning.py, eval/promote.py, POST /api/feedback): capture, review, keep as a test."""
import json
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage

from app import api, learning
from app.agent import flags
from app.agent.guards import redact
from eval import promote

BRANCH = {"branch_id": "66b38e6f50d929a6d91472d4", "name": "Gulberg", "city": "Lahore", "open_now": True}
SID = "c" * 32
GUEST = "d" * 32


@pytest.fixture(autouse=True)
def tmp_logs(tmp_path, monkeypatch):
    """Every test writes its own logs, never logs/."""
    monkeypatch.setattr(learning, "LOGS", tmp_path)
    monkeypatch.setattr(learning, "FEEDBACK_FILE", tmp_path / "feedback.jsonl")
    monkeypatch.setattr(learning, "REVIEW_FILE", tmp_path / "review.jsonl")
    monkeypatch.setattr(learning, "TRACE_FILE", tmp_path / "traces.jsonl")
    return tmp_path


def flag_line(turn, found, at="2026-11-17T10:00:00Z", **kw):
    return {"at": at, "customer": "guest:x", "thread_id": f"{BRANCH['branch_id']}:guest:{SID}", "turn_id": turn,
            "flags": found, "action": None, "message": kw.get("message", "and party size?"),
            "answer": kw.get("answer", "I'm doing great!"), "context": kw.get("context", ["how much is chicken tikka"]),
            **{k: v for k, v in kw.items() if k in ("rejected", "gaps")}}


# ---------- capture ----------

@pytest.fixture
def client(monkeypatch):
    msgs = [HumanMessage("how much is chicken tikka", id="h1"), AIMessage("Rs 690 for a Small."),
            HumanMessage("and party size? call me on 0300-1234567", id="h2"), AIMessage("I'm doing great!")]

    class FakeGraph:
        def get_state(self, cfg):
            mine = cfg["configurable"]["thread_id"] == f"{BRANCH['branch_id']}:guest:{SID}"
            return SimpleNamespace(values={"messages": msgs} if mine else {})

    monkeypatch.setattr(api, "graph", lambda: FakeGraph())
    monkeypatch.setattr(api, "branches", lambda: [BRANCH])
    monkeypatch.setattr(api, "limiter", api.RateLimiter(50))
    return TestClient(api.app)


def rate(client, message_id="h2", session=SID, **body):
    return client.post("/api/feedback", json={"branch_id": BRANCH["branch_id"], "session_id": session,
                                              "message_id": message_id, "rating": "down", **body},
                       headers={"X-Guest-Id": GUEST})


def test_feedback_is_stored_with_the_answer_it_rates(client, tmp_logs):
    assert rate(client, comment="I asked the price").json() == {"ok": True}
    e = json.loads((tmp_logs / "feedback.jsonl").read_text())
    assert (e["turn_id"], e["rating"], e["comment"]) == ("h2", "down", "I asked the price")
    assert e["answer"] == "I'm doing great!" and e["context"] == ["how much is chicken tikka"]
    assert "0300" not in e["message"] and e["customer"] == f"guest:{GUEST}"  # redacted; who, for profiles


def test_feedback_only_on_a_real_answer_in_your_own_chat(client):
    assert rate(client, message_id="nope").status_code == 404
    assert rate(client, session="e" * 32).status_code == 404  # someone else's (or no) chat
    assert client.post("/api/feedback", json={"branch_id": BRANCH["branch_id"], "session_id": SID,
                                              "message_id": "h2", "rating": "meh"}).status_code == 422


def test_rating_again_replaces_the_earlier_rating():
    entries = [{"at": "1", "turn_id": "h2", "rating": "down"}, {"at": "2", "turn_id": "h2", "rating": "up"}]
    assert learning.latest_feedback(entries)["h2"]["rating"] == "up"


def test_every_answer_has_an_id_to_rate():
    out = api.public_response({"answer": "x", "message_id": "h2"}, SID, None)
    assert out["message_id"] == "h2"


@pytest.mark.parametrize("said", ["no, I meant the burger", "that's not what I asked", "you got it wrong",
                                  "nahi mera matlab zinger tha", "maine to large kaha tha", "galat hai yeh"])
def test_a_correction_is_implicit_feedback(said):
    assert flags.CORRECTED in flags.detect(said, [], [], None)


def test_what_the_data_lacked_is_recorded():
    steps = [{"tool": "search_menu", "args": {"query": "sushi"}, "result": {"note": "no_match", "items": []}},
             {"tool": "search_faq", "args": {"query": "gift cards"}, "result": {"faqs": []}},
             {"draft": "x", "guard_problems": ["amount(s) [700.0] not found in tool results"]}]
    found = flags.detect("sushi? and gift cards", [], steps, None)
    assert flags.NO_MATCH in found and flags.FAQ_GAP in found
    line = json.loads(flags.log_line("at", "t", "h1", found, None, "sushi?", redact, "guest:x", "We don't have it.",
                                     ["hi"], steps))
    assert line["gaps"] == {"no_match": ["sushi"], "faq_gap": ["gift cards"]}
    assert line["rejected"] == ["amount(s) [700.0] not found in tool results"] and line["context"] == ["hi"]


# ---------- review ----------

def test_queue_merges_signals_worst_first_with_where_the_fix_goes():
    flagged = [flag_line("h1", ["faq_gap"], gaps={"faq_gap": ["gift cards"]}),
               flag_line("h2", ["guard_retry"], rejected=["amount(s) [700.0] not found"]),
               flag_line("h3", ["abuse"])]  # behaviour, not a mistake: `make flags` reviews it
    feedback = [{"at": "2026-11-17T10:01:00Z", "turn_id": "h4", "rating": "down", "comment": "wrong price",
                 "message": "zinger?", "answer": "Rs 100", "context": []}]
    found = learning.items(flagged, feedback, [])
    assert [i["turn_id"] for i in found] == ["h4", "h2", "h1"]
    assert found[0]["signals"] == ["thumbs_down"] and found[0]["comment"] == "wrong price"
    assert found[1]["fix_area"].startswith("prompt") and found[2]["fix_area"].startswith("faq")


def test_a_thumbs_up_moves_a_flagged_answer_down_the_queue():
    flagged = [flag_line("h1", ["guard_retry"]), flag_line("h2", ["faq_gap"])]
    found = learning.items(flagged, [{"at": "x", "turn_id": "h1", "rating": "up"}], [])
    assert [i["turn_id"] for i in found] == ["h2", "h1"]


def test_marking_takes_an_item_off_the_open_queue(tmp_logs):
    (tmp_logs / "flags.jsonl").write_text(json.dumps(flag_line("h1", ["corrected"])) + "\n")
    assert [i["turn_id"] for i in learning.queue()] == ["h1"]
    learning.mark("h1", "wont_fix", "the customer changed their mind")
    assert learning.queue() == [] and learning.queue("wont_fix")[0]["note"] == "the customer changed their mind"
    with pytest.raises(ValueError):
        learning.mark("h1", "done")


def test_insights_show_what_repeats():
    flagged = [flag_line(f"h{n}", ["no_match"], gaps={"no_match": ["Sushi"]}) for n in range(3)]
    flagged.append(flag_line("h9", ["guard_retry"], rejected=["amount(s) [700.0] not found in tool results"]))
    data = learning.insights(learning.items(flagged, [], []))
    assert data["asked_for_not_found"][0] == ("sushi", 3)
    assert data["rules_broken"][0][1] == 1 and dict(data["open_by_fix_area"])["menu words or demand"] == 3


def test_trend_per_week_against_all_turns():
    traces = [{"at": "2026-11-16T10:00:00Z"}] * 10 + [{"at": "2026-11-23T10:00:00Z"}] * 4
    flagged = [flag_line("h1", ["bot_failure"], at="2026-11-16T10:00:00Z"),
               flag_line("h2", ["bot_failure"], at="2026-11-16T11:00:00Z")]
    feedback = [{"at": "2026-11-23T10:00:00Z", "turn_id": "h5", "rating": "up"}]
    weeks = learning.trend(flagged, feedback, traces)
    assert weeks[0]["week"] == "2026-W47" and weeks[0]["rates"] == {"bot_failure": 0.2}
    assert weeks[1]["thumbs_up"] == 1 and weeks[1]["turns"] == 4


# ---------- keep it as a test ----------

def test_a_reviewed_chat_becomes_a_whole_conversation_case(tmp_logs, tmp_path, monkeypatch, capsys):
    golden = tmp_path / "golden.yaml"
    golden.write_text(yaml.safe_dump([{"id": "learned-004", "category": "learned"}]))
    monkeypatch.setattr(promote, "GOLDEN", golden)
    (tmp_logs / "flags.jsonl").write_text(json.dumps(flag_line("h2", ["repeating", "frustrated"])) + "\n")
    assert promote.main(["h2"]) == 2  # no expectation: refused
    assert promote.main(["h2", "--mentions-any", "Rs 3000", "--forbid", "I'm doing great", "--note", "small talk"]) == 0
    case = yaml.safe_load(golden.read_text())[-1]
    assert case["id"] == "learned-005" and case["branch"] == "gulberg" and case["user"] == "guest"
    assert case["messages"] == ["how much is chicken tikka", "and party size?"]  # the whole conversation
    assert case["expect"] == {"mentions_any": ["Rs 3000"], "forbid": ["I'm doing great"]}
    assert case["source_turn_id"] == "h2"
    fixed = learning.queue("fixed")[0]
    assert fixed["case_id"] == "learned-005" and learning.queue() == []


def test_promote_dry_run_writes_nothing(tmp_logs, tmp_path, monkeypatch):
    golden = tmp_path / "golden.yaml"
    golden.write_text("[]\n")
    monkeypatch.setattr(promote, "GOLDEN", golden)
    (tmp_logs / "flags.jsonl").write_text(json.dumps(flag_line("h2", ["corrected"])) + "\n")
    assert promote.main(["h2", "--tools", "search_menu", "--dry-run"]) == 0
    assert golden.read_text() == "[]\n" and learning.queue()[0]["status"] == "open"
