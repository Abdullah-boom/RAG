"""Dynamic history (app/agent/memory.py): what gets recalled, what never does, and the model's own search."""
import zlib

import numpy as np
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.memory import InMemorySaver

from app import config
from app.agent import graph as g
from app.agent import memory

DIM = 1024


def fake_embed(texts):
    """Bag of words, hashed: texts that share words are close. Deterministic, no model download."""
    out = np.zeros((len(texts), DIM), dtype=np.float32)
    for row, t in zip(out, texts):
        for w in memory._words(t) or {"_"}:
            row[zlib.crc32(w.encode()) % DIM] += 1
    return out / np.linalg.norm(out, axis=1, keepdims=True)


@pytest.fixture(autouse=True)
def hashed_embeddings(monkeypatch):
    monkeypatch.setattr(memory, "embed", fake_embed)


def ex(i, q, a):
    return memory.Exchange(f"h{i}", q, a)


def test_exchanges_pair_question_with_answer():
    msgs = [HumanMessage("hi", id="h1"), AIMessage("hello"), HumanMessage("deals?", id="h2"), AIMessage("Friday Feast"),
            HumanMessage("unanswered", id="h3")]
    assert [(e.id, e.answer) for e in memory.exchanges(msgs)] == [("h1", "hello"), ("h2", "Friday Feast")]


def test_vectors_survive_packing():
    v = fake_embed(["friday feast deal"])[0]
    assert float(memory._unpack(memory._pack(v)) @ v) > 0.99
    assert len(memory._pack(v)) <= DIM * 4 // 3 + 4  # int8 + base64: 1 byte a dimension (real model: 384)


def test_words_ignore_filler_and_plurals():
    assert memory._words("does it have onions?") == {"onion"}
    assert memory._words("allergy") == memory._words("allergic")
    assert "earlier" not in memory._words("add the deal you mentioned earlier")


def test_recall_needs_a_shared_word():
    exs = [ex(1, "no onions please, I'm allergic", "Noted."), ex(2, "is the DHA branch open?", "Open till 2 AM."),
           ex(3, "mujhe spicy chahiye", "Spicy Ranch Pizza try karein.")]
    records = memory.with_vectors({}, exs)
    assert [e.id for e in memory.recall("does the pizza have onions?", exs, records, 3)] == ["h1", "h3"]
    assert memory.recall("thanks a lot", exs, records, 3) == []


def test_recall_keeps_the_best_k_in_chat_order():
    exs = [ex(i, f"question about deal number {i}", "answer") for i in range(5)]
    exs.append(ex(9, "deal deal friday deal", "the friday deal"))
    hits = memory.recall("friday deal", exs, memory.with_vectors({}, exs), 2)
    assert len(hits) == 2 and hits[-1].id == "h9"
    assert [e.id for e in hits] == [e.id for e in exs if e in hits]  # oldest first


def test_vectors_are_computed_once(monkeypatch):
    exs = [ex(1, "onions", "noted")]
    records = memory.with_vectors({}, exs)
    monkeypatch.setattr(memory, "embed", lambda texts: pytest.fail("embedded again"))
    assert memory.with_vectors(records, exs) is records


def test_remember_skips_and_prunes():
    records = {"old": {"skip": False}, "h1": {"skip": False, "vec": "x"}}
    out = memory.remember(records, "h2", keep=False, live_ids={"h1", "h2"})
    assert out == {"h1": {"skip": False, "vec": "x"}, "h2": {"skip": True}}
    msgs = [HumanMessage("add 2 zingers", id="h2"), AIMessage("Added.")]
    assert memory.older(msgs, [], out) == []  # a skipped turn is never recalled


def test_search_finds_and_reports_nothing():
    exs = [ex(1, "what deals on friday?", "Friday Feast is Rs 1999.")]
    records = memory.with_vectors({}, exs)
    found = memory.search("friday deal", exs, records)
    assert found["matches"][0]["customer"] == "what deals on friday?" and "out of date" in found["note"]
    assert memory.search("password reset", exs, records)["matches"] == []


def test_render():
    assert memory.render([], can_search=False) == ""
    block = memory.render([ex(1, "no onions please", "Noted.")], can_search=True)
    assert "Customer: no onions please" in block and "search_chat_history" in block


# ---------- the graph ----------

@pytest.fixture
def chat(monkeypatch):
    """A scripted graph with a 2-exchange window. Returns (say, calls): say(text) runs one turn; calls holds
    (system prompt, history messages, allowed tools) for each model call."""
    monkeypatch.setattr(config, "HISTORY_TURNS", 2)
    monkeypatch.setattr(config, "HISTORY_MODE", "dynamic")
    monkeypatch.setattr(g.repo, "get_branch_status", lambda b: {"branch": "Gulberg", "city": "Lahore"})
    monkeypatch.setattr(g, "price_cart", lambda lines, b: {"lines": [], "item_count": 0, "subtotal": 0})
    monkeypatch.setattr(g, "_trace", lambda r: None)
    monkeypatch.setattr(g, "_menu_names", lambda: ())
    monkeypatch.setattr(g, "prefetch_tools", lambda said: [])
    calls, script = [], []

    def llm(msgs, allow_tools):
        system = msgs[0].content if isinstance(msgs[0], SystemMessage) else ""
        calls.append((system, msgs[1:], allow_tools or []))
        return script.pop(0) if script else AIMessage(content="Okay.")

    monkeypatch.setattr(g, "_invoke_llm", llm)
    graph = g.build_graph(InMemorySaver())
    cfg = {"configurable": {"thread_id": "t", "user_id": None, "branch_id": "b"}}

    def say(text, *replies):
        script.extend(replies)
        return graph.invoke({"messages": [HumanMessage(content=text)], "cart": []}, config=cfg)

    return say, calls, graph, cfg


def test_old_allergy_comes_back_when_relevant(chat):
    say, calls, _, _ = chat
    say("no onions please, I am allergic to onion")
    say("which branches are in Lahore")
    say("how do I reset my app password")
    say("what time do you close tonight")
    calls.clear()
    say("does the tikka pizza have onions?")
    system, history, allowed = calls[0]
    assert "<earlier_in_chat>" in system and "allergic to onion" in system
    assert all("allergic" not in m.content for m in history)  # not sent twice
    assert memory.TOOL in allowed  # older exchanges remain hidden: the model may search them


def test_nothing_extra_while_the_chat_fits_the_window(chat):
    say, calls, _, _ = chat
    say("no onions please")
    calls.clear()
    say("does the pizza have onions?")
    system, _, allowed = calls[0]
    assert "<earlier_in_chat>" not in system and memory.TOOL not in allowed


def test_window_mode_is_the_old_behaviour(chat, monkeypatch):
    monkeypatch.setattr(config, "HISTORY_MODE", "window")
    say, calls, _, _ = chat
    for text in ["no onions please", "which branches", "reset password", "closing time"]:
        say(text)
    calls.clear()
    say("does the pizza have onions?")
    system, _, allowed = calls[0]
    assert "<earlier_in_chat>" not in system and memory.TOOL not in allowed


def test_model_searches_the_chat_before_answering(chat):
    say, calls, graph, cfg = chat
    say("tell me about the friday feast deal")
    say("which branches are in Lahore")
    say("how do I reset my app password")
    say("what time do you close tonight")
    search = AIMessage(content="", tool_calls=[{"name": memory.TOOL, "id": "s1", "args": {"query": "friday feast"}}])
    calls.clear()
    out = say("ok and the thing from before?", search, AIMessage(content="That was the Friday Feast."))
    assert len(calls) == 2  # searched, then answered: one turn, no question back to the customer
    assert out["response"]["answer"] == "That was the Friday Feast."
    assert out["response"]["debug"]["tools"] == [memory.TOOL]
    result = calls[1][1][-1]  # the tool result the model read
    assert "friday feast deal" in result.content
    state = graph.get_state(cfg).values
    assert all(m.type != "tool" for m in state["messages"])  # tool traffic still leaves memory


def test_small_talk_is_never_recalled(chat):
    say, _, graph, cfg = chat
    say("hello")
    say("no onions please, I am allergic to onion")
    records = graph.get_state(cfg).values["recall"]
    assert [r["skip"] for r in records.values()] == [True, False]


@pytest.mark.parametrize("change", [{"tools_called": ["add_to_cart"]}, {"cart": [{"item_id": "z", "qty": 2}]},
                                    {"fallback": True}, {"steps": [{"behaviour": "thanks"}]}])
def test_turns_that_are_never_recalled(change):
    state = {"messages": [HumanMessage("add 2 zingers", id="h1")], "turn_id": "h1", "steps": [], "tools_called": [],
             "cart": [], "cart_before": [], **change}
    assert g._remember(state)["h1"]["skip"] is True


def test_a_complaint_is_kept():
    state = {"messages": [HumanMessage("pizza was cold", id="h1")], "turn_id": "h1", "tools_called": [],
             "steps": [{"behaviour": "complain"}], "cart": [], "cart_before": []}
    assert g._remember(state)["h1"]["skip"] is False


# ---------- standing preferences: kept by code, not by the model noticing an old message ----------

from app.agent import understand  # noqa: E402


def plan(**kw):
    return understand.Plan(**{"intent": "unclear", "language": "english", **kw})


def test_standing_preferences_add_up_and_budget_replaces():
    s = g._standing({}, "I'm allergic to mushrooms", plan(avoid="mushroom"))
    s = g._standing(s, "pyaz pasand nahi", plan(avoid="onion"))
    s = g._standing(s, "budget 1000 hai", plan(budget=1000))
    s = g._standing(s, "actually budget 1500 hai", plan(budget=1500))
    assert s == {"avoid": ["mushroom", "onion"], "budget": 1500}


def test_filler_negations_are_not_preferences():
    assert g._standing({}, "not sure, no problem", plan()) == {}
    assert g._standing({}, "no idea", None) == {}  # planner down: nothing guessed


def test_a_stated_preference_is_never_small_talk():
    _, topics = understand.route(plan(intent="chat", avoid="onion"), "mujhe pyaz pasand nahi")
    assert topics != ["chat"]


def test_avoid_filters_a_whole_category():
    pizzas = [{"name": "Chicken Tikka", "description": "chicken with onion", "type": "pizza"},
              {"name": "Cheese Lover", "description": "cheese and sauce", "type": "pizza"}]
    out = g._ground_wish({"tool_results": [{"match": "category", "items": pizzas}], "messages": []}, "pizza", "onion")
    assert [i["name"] for i in out["tool_results"][0]["items"]] == ["Cheese Lover"]
    same = g._ground_wish({"tool_results": [{"match": "category", "items": pizzas}], "messages": []}, "pizza", None)
    assert len(same["tool_results"][0]["items"]) == 2  # no avoid: a category stays whole


def test_standing_line_in_the_prompt():
    assert g._standing_line({}) == ""
    line = g._standing_line({"avoid": ["onion", "mushroom"], "budget": 1000})
    assert "doesn't want onion, mushroom" in line and "budget Rs 1000" in line and "can't confirm" in line


@pytest.mark.parametrize("said", ["my budget is only 1000 rupees today", "mera budget sirf 1000 hai"])
def test_budget_with_words_in_between_is_kept(said):
    assert g._standing({}, said, plan(budget=1000)) == {"budget": 1000}


@pytest.mark.parametrize("said, back", [("actually onions are fine now", "onion"), ("pyaz chal jayega", "onion")])
def test_a_preference_can_be_taken_back(said, back):
    s = g._standing({"avoid": ["onion", "mushroom"], "budget": 1000}, said, plan(takes_back=back))
    assert s == {"avoid": ["mushroom"], "budget": 1000}


def test_the_budget_can_be_taken_back():
    assert g._standing({"budget": 1000}, "forget the budget", plan(takes_back="budget")) == {}


def test_a_planner_slip_cannot_drop_an_allergy():
    """The customer never mentioned mushrooms in this message: the planner's take-back is ignored."""
    s = g._standing({"avoid": ["mushroom"]}, "onions are fine now", plan(takes_back="mushroom onion"))
    assert s == {"avoid": ["mushroom"]}
