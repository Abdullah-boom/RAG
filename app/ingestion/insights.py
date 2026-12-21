"""What the menu data itself says, and where it is too thin for the bot to answer well. Computed from the index
(the same data search uses), no hand-made lists, so it stays true as the menu changes. Run: make review ARGS=data.

  thin_descriptions   items whose description says nothing beyond the name ("10 Pcs Hotshots"): the bot can't say
                      what they are, recommend them for a taste, or filter them by an ingredient someone avoids.
  untyped_categories  categories with no kind in item_types.yaml: the bot can't say an item "is a pizza".
  unbacked_synonyms   synonyms that tie a customer word to ONE product when that product's data doesn't say it
                      (zinger -> bazinga). General rule for synonyms.yaml: map words to what translates, respells or
                      describes them (kind / description words); point at a product only when its data backs it.
                      Translations can't be checked by code ("raat" is night): a person confirms those.

The fix for a thin description is in the data (the business team), not a synonym.
"""
import difflib
import re
from typing import Dict, List

from app.data.repositories import item_type
from app.retrieval import _sound, _synonyms, index

UNITS = {"pcs", "pc", "piece", "pieces", "with", "and", "the", "of", "in", "a", "an", "single", "regular", "small",
         "medium", "large"}
SPELLING = 0.7  # sound-alike: "burgar" is a spelling of the backed "burger"


def _words(text: str) -> List[str]:
    return re.findall(r"[a-z]+", (text or "").lower())


def menu_rows() -> List[dict]:
    """One row per distinct item name: name, categories, deal flag, description, the searchable text."""
    rows = {}
    for d in index().docs:
        m = d["metadata"]
        if m.get("kind") != "menu":
            continue
        desc = next((line[len("Description:"):].strip() for line in d["text"].splitlines()
                     if line.startswith("Description:")), "")
        rows.setdefault(m["name"].strip().lower(), {"name": m["name"], "categories": m.get("categories") or [],
                                                    "is_deal": bool(m.get("is_deal")), "description": desc,
                                                    "text": d["text"].lower()})
    return list(rows.values())


def thin_descriptions(rows: List[dict]) -> List[str]:
    out = []
    for r in rows:
        extra = set(_words(r["description"])) - set(_words(r["name"])) - UNITS
        if not extra:
            out.append(r["name"])
    return sorted(out, key=str.lower)


def untyped_categories(rows: List[dict]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for r in rows:
        if not r["is_deal"] and item_type(r["categories"], False) is None:
            for c in r["categories"] or ["(no category)"]:
                counts[c] = counts.get(c, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def _backed(key: str, product_texts: List[str]) -> bool:
    words = [w for w in _words(key) if len(w) > 2]
    return bool(words) and any(all(w[:5] in t for w in words) for t in product_texts)


DISTINCT_NAMES = 2  # a word in the names of at most this many items is a product's name ("bazinga"); more is a kind


def unbacked_synonyms(rows: List[dict], synonyms: Dict[str, list]) -> List[dict]:
    """(key -> value) where value is a product's own name word (in the names of at most DISTINCT_NAMES items, so
    not a kind like "tikka" or "fries") and neither the key, nor a spelling of a key that is backed, appears in
    those products' data."""
    texts = {r["name"]: r["text"] for r in rows}

    def products(value: str) -> List[str]:
        return [n for n in texts if re.search(rf"\b{re.escape(value)}\b", n.lower())]

    def ordinary(value: str, own: List[str]) -> bool:
        """Used in OTHER items' descriptions or categories ("spicy", "mushroom"): vocabulary, not a name. Deal
        descriptions don't count: they list product names ("2 Bazinga burgers")."""
        pattern = re.compile(rf"\b{re.escape(value)}\b")
        return any(pattern.search((r["description"] + " " + " ".join(r["categories"])).lower())
                   for r in rows if not r["is_deal"] and r["name"] not in own)

    product_values = {}
    for values in synonyms.values():
        for v in values:
            v_low = str(v).lower()
            found = products(v_low)
            if 0 < len(found) <= DISTINCT_NAMES and not ordinary(v_low, found):
                product_values[v_low] = found
    backed = {(k, str(v).lower()) for k, vals in synonyms.items() for v in vals if str(v).lower() in product_values
              and _backed(k, [texts[n] for n in product_values[str(v).lower()]])}
    out = []
    for key, values in synonyms.items():
        if not re.search(r"[a-z]", key.lower()):
            continue  # Urdu script: a translation, for a person to confirm
        for v in values:
            v_low = str(v).lower()
            if v_low not in product_values or (key, v_low) in backed:
                continue
            if any(v2 == v_low and difflib.SequenceMatcher(None, _sound(key), _sound(k2)).ratio() >= SPELLING
                   for k2, v2 in backed):
                continue  # "burgar": a spelling of the backed "burger"
            out.append({"word": key, "maps_to": v, "products": product_values[v_low]})
    return out


def report() -> dict:
    rows = menu_rows()
    return {"items": len(rows), "thin_descriptions": thin_descriptions(rows),
            "untyped_categories": untyped_categories(rows), "unbacked_synonyms": unbacked_synonyms(rows, _synonyms())}


# ---------- what the data can't decide: ask the model, with a closed set of answers ----------

CHECK_BATCH = 12
LABELS = ("spelling", "translation", "kind", "same_product_claim", "unsure")
CHECK_PROMPT = """You review search synonyms for a Pakistani fast-food menu (English, Roman Urdu, Urdu).
Each line is: customer word -> menu word (product names it appears in).
Label each with exactly one of:
- spelling: the customer word is a misspelling or variant spelling of the menu word
- translation: same meaning in another language or script (Roman Urdu "pani" -> "water")
- kind: the customer word names a kind or quality the menu word belongs to ("snack" -> "nuggets", "coke" -> "drink")
- same_product_claim: the customer word is a DIFFERENT specific product or brand, and the mapping claims it is
  this product ("zinger" -> "bazinga": another chain's burger is not our Bazinga)
- unsure: you are not sure
Answer only JSON: {"labels": [{"n": <line number>, "label": "<label>", "why": "<max 12 words>"}]}

"""


def check(entries: List[dict], llm=None) -> List[dict]:
    """Label the unbacked synonyms the data can't decide. Suggestions only: a person changes synonyms.yaml."""
    if not entries:
        return []
    if llm is None:
        from app import config
        from app.agent.graph import _openrouter
        llm = _openrouter(config.OPENROUTER_MODEL, 60).bind(response_format={"type": "json_object"})
    import json
    from langchain_core.messages import HumanMessage
    out = []
    for start in range(0, len(entries), CHECK_BATCH):  # small batches: the reply fits the model's answer limit
        batch = entries[start:start + CHECK_BATCH]
        lines = "\n".join(f"{n}. {e['word']} -> {e['maps_to']} ({', '.join(e['products'])})"
                          for n, e in enumerate(batch, 1))
        try:
            labels = json.loads(llm.invoke([HumanMessage(CHECK_PROMPT + lines)]).content).get("labels") or []
            why_failed = ""
        except Exception as e:  # noqa: BLE001 - no model: these stay for a person
            labels, why_failed = [], f"check unavailable ({type(e).__name__})"
        by_n = {l.get("n"): l for l in labels if isinstance(l, dict)}
        for n, e in enumerate(batch, 1):
            got = by_n.get(n) or {}
            label = got.get("label") if got.get("label") in LABELS else "unsure"  # closed set: else unsure
            out.append({**e, "label": label, "why": why_failed or str(got.get("why", ""))[:100]})
    return out
