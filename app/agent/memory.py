"""Dynamic history (HISTORY_MODE=dynamic): the model sees the last HISTORY_TURNS exchanges as now, plus up to
HISTORY_RECALL older exchanges that match the customer's message, and it can search the rest of the chat itself
with the search_chat_history tool before it answers.

Cost: an exchange is embedded once, the first time it falls out of the window (~4 ms with the local multilingual
model already used for search), and kept int8 in the thread state (~0.5 KB). A chat that fits the window never
embeds anything; after that each turn embeds the new message once.

Matching = meaning (cosine) + shared content words. Meaning alone is not enough with this model: any Roman Urdu
question scores ~0.4 against any Roman Urdu exchange just for the language. So an exchange is recalled only when
it shares a content word with the message (spelling-normalised, food synonyms expanded) or is a very close match.

Never recalled: small talk and fixed replies, fallbacks, failed turns, and cart / checkout turns. The live cart,
order type and payment choice are in the prompt's context block; an old "added 2 Zingers" would contradict them.
"""
import base64
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Set

import numpy as np
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage

from app.retrieval import _sound, _tokens, embed, expand_query

TOOL = "search_chat_history"
RECALL_MIN_SCORE = 0.35  # cosine + word bonus, for an exchange that shares a content word with the message
CLOSE_MATCH = 0.60  # cosine alone: recalled even without a shared word
SEARCH_MIN_SCORE = 0.25  # the model asked: a looser bar, it decides what is relevant...
SEARCH_CLOSE = 0.40  # ...but still a shared word or real closeness (unrelated pairs reach ~0.26)
WORD_WEIGHT = 0.5
EMBED_CHARS = 400  # the model reads ~128 tokens; the question comes first
SHOW_CHARS = 300  # per side, in the prompt
SEARCH_RESULTS = 3
MAX_RECORDS = 200

# Words that say nothing about WHAT was discussed (English + Roman Urdu); "earlier" / "batayi" point at the past.
STOP = set("""the a an is are was were be been you your me my i it its of in on for and or to what which who how do
does did can could please would will with this that these those there here have has had any some just also about
from at by as not no yes ok okay want need get give tell told said say mentioned earlier before again add show one
kya hai hain ha ka ki ke ko se mein main mujhe mera meri mere aap ap apka yeh ye woh wo wala wali kar karo kardo do
de dein na nahi to bhi aur jo pehle abhi hoga hogi isme is us ek kuch sab chahiye tha thi thay hum batayi bataya
bola kaha""".split())


@dataclass(frozen=True)
class Exchange:
    id: str  # the customer message's id: the key in the thread's `recall` records
    question: str
    answer: str

    def text(self) -> str:
        return f"{self.question}\n{self.answer}"[:EMBED_CHARS]


def exchanges(messages: Iterable[AnyMessage]) -> List[Exchange]:
    """Customer message + the answer right after it, oldest first. Memory keeps only these two per turn."""
    msgs, out = list(messages), []
    for m, nxt in zip(msgs, msgs[1:]):
        if (isinstance(m, HumanMessage) and isinstance(nxt, AIMessage) and isinstance(m.content, str)
                and isinstance(nxt.content, str) and nxt.content):
            out.append(Exchange(m.id, m.content, nxt.content))
    return out


def older(past: List[AnyMessage], shown: List[AnyMessage], records: Dict[str, dict]) -> List[Exchange]:
    """Exchanges before this message that the window doesn't show and that may be recalled."""
    in_window = {m.id for m in shown}
    return [e for e in exchanges(past) if e.id not in in_window and not (records.get(e.id) or {}).get("skip")]


def remember(records: Dict[str, dict], turn_id: str, keep: bool, live_ids: Set[str]) -> Dict[str, dict]:
    """This turn's record (vector added later, if it ever leaves the window); records of messages that are gone
    are dropped, and at most MAX_RECORDS kept."""
    out = {k: v for k, v in records.items() if k in live_ids}
    out[turn_id] = {"skip": not keep}
    return dict(list(out.items())[-MAX_RECORDS:])


def _pack(v: np.ndarray) -> str:
    return base64.b64encode(np.clip(np.round(v * 127), -127, 127).astype(np.int8).tobytes()).decode()


def _unpack(s: str) -> np.ndarray:
    v = np.frombuffer(base64.b64decode(s), dtype=np.int8).astype(np.float32)
    return v / (np.linalg.norm(v) or 1.0)


def with_vectors(records: Dict[str, dict], exs: List[Exchange]) -> Dict[str, dict]:
    """Embed the exchanges that have no vector yet, in one batch. Returns a new dict (state is replaced, not
    mutated)."""
    todo = [e for e in exs if not (records.get(e.id) or {}).get("vec")]
    if not todo:
        return records
    out = dict(records)
    for e, v in zip(todo, embed([e.text() for e in todo])):
        out[e.id] = {**(out.get(e.id) or {}), "vec": _pack(v)}
    return out


def _words(text: str) -> Set[str]:
    """Content words, spelling-normalised and cut to a 5-letter stem: allergy ~ allergic, onions ~ onion,
    burger ~ burgers, deliver ~ delivery. A single-word search ("allergy") scores only ~0.25 on meaning."""
    words = (_sound(w) for w in _tokens(expand_query(text)) if len(w) >= 3 and w not in STOP)
    return {w[:5] if len(w) > 5 else w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words}


def _ranked(query: str, exs: List[Exchange], records: Dict[str, dict], min_score: float,
            close: float) -> List[Exchange]:
    """Best first. An exchange counts when it shares a content word with the query or its cosine reaches `close`."""
    if not exs or not query.strip():
        return []
    q_vec, q_words = embed([query])[0], _words(query)
    scored = []
    for e in exs:
        packed = (records.get(e.id) or {}).get("vec")
        if not packed:
            continue
        cos = float(_unpack(packed) @ q_vec)
        shared = len(q_words & _words(e.text())) / len(q_words) if q_words else 0.0
        if (shared or cos >= close) and cos + WORD_WEIGHT * shared >= min_score:
            scored.append((cos + WORD_WEIGHT * shared, e))
    scored.sort(key=lambda s: -s[0])
    return [e for _, e in scored]


def recall(query: str, exs: List[Exchange], records: Dict[str, dict], k: int) -> List[Exchange]:
    """Up to k older exchanges that match the message, oldest first (as they happened)."""
    hits = set(e.id for e in _ranked(query, exs, records, RECALL_MIN_SCORE, CLOSE_MATCH)[:k])
    return [e for e in exs if e.id in hits]


def search(query: str, exs: List[Exchange], records: Dict[str, dict]) -> dict:
    """search_chat_history: the model's own look further back. Exchanges already in the prompt are left out."""
    hits = set(e.id for e in _ranked(query, exs, records, SEARCH_MIN_SCORE, SEARCH_CLOSE)[:SEARCH_RESULTS])
    found = [{"customer": e.question[:SHOW_CHARS], "you": e.answer[:SHOW_CHARS]} for e in exs if e.id in hits]
    if not found:
        return {"matches": [], "note": "Nothing earlier in this chat matches. If you need it, ask the customer."}
    return {"matches": found, "note": "Earlier in this chat, oldest first. Prices, the cart and order status in "
                                      "them may be out of date: look those up again before stating them."}


def render(hits: List[Exchange], can_search: bool) -> str:
    """The block appended to the system prompt; empty when there's nothing to say."""
    if not hits and not can_search:
        return ""
    lines = ["<earlier_in_chat>"]
    if hits:
        lines.append("Older messages from this conversation that may relate to the customer's latest message, oldest "
                     "first. Use them to understand what the customer refers to or told you before (a preference, an "
                     "allergy, something you mentioned). Prices, the cart and order status in them may be out of "
                     "date: look those up again before stating them.")
        for e in hits:
            lines += [f"Customer: {e.question[:SHOW_CHARS]}", f"You: {e.answer[:SHOW_CHARS]}"]
    if can_search:
        lines.append("This chat has older messages you can't see. If the customer refers to something said earlier "
                     "that isn't here, call search_chat_history before answering; if it isn't found, ask them.")
    lines.append("</earlier_in_chat>")
    return "\n".join(lines)


def query_text(said: str, plan: Optional[dict]) -> str:
    """The message plus the planner's English reading of it ("pyaz" -> items / wish), so words can match."""
    plan = plan or {}
    extra = [i.get("name") or "" for i in plan.get("items") or []] + [plan.get("wish") or ""]
    return " ".join([said] + [x for x in extra if x])
