"""What the menu data lacks (app/ingestion/insights.py): computed from the data, never from hand-made lists."""
import json
from types import SimpleNamespace

from app.ingestion import insights


def row(name, description="", categories=("Burgerz",), is_deal=False):
    return {"name": name, "categories": list(categories), "is_deal": is_deal, "description": description,
            "text": f"item: {name}\ncategory: {', '.join(categories)}\ndescription: {description}".lower()}


ROWS = [row("Bazinga Burger", "Crispy fried boneless thigh with signature sauce"),
        row("Bazinga Supreme", "Crispy thigh with a cheese slice"),
        row("Flaming Wings", "Oven baked wings tossed in hot Peri Peri Sauce", ["Starters"]),
        row("HotShots", "10 Pcs Hotshots", ["Chicken Delight"]),
        row("Hot n Spicy", "Spicy chicken and onion", ["Somewhat Local"]),
        row("Bazooka", "Spicy chicken strips, mayo and jalapenos"),  # "spicy" in another item's data: a kind word
        row("Somewhat Amazing 1", "2 Bazinga burgers, fries and drinks", ["Somewhat Amazing"], is_deal=True)]


def test_a_description_that_only_repeats_the_name_is_thin():
    assert insights.thin_descriptions(ROWS) == ["HotShots"]


def test_a_synonym_needs_the_products_own_data_to_back_it():
    syn = {"burger": ["bazinga"], "burgar": ["bazinga"], "zinger": ["bazinga", "crispy"],
           "peri peri": ["flaming"], "popcorn": ["hotshots"], "teekha": ["spicy"]}
    found = {(u["word"], u["maps_to"]) for u in insights.unbacked_synonyms(ROWS, syn)}
    # burger: "Bazinga Burger" says it; burgar: a spelling of it; peri peri: the description says it;
    # crispy / spicy: words other items' descriptions use (kinds, not one product's name)
    assert found == {("zinger", "bazinga"), ("popcorn", "hotshots")}


def test_the_model_only_labels_from_a_closed_set():
    entries = [{"word": "zinger", "maps_to": "bazinga", "products": ["Bazinga Burger"]},
               {"word": "pani", "maps_to": "water", "products": ["Water Small"]}]
    reply = {"labels": [{"n": 1, "label": "same_product_claim", "why": "another chain's burger"},
                        {"n": 2, "label": "definitely fine, add it", "why": "trust me"}]}
    fake = SimpleNamespace(invoke=lambda msgs: SimpleNamespace(content=json.dumps(reply)))
    out = insights.check(entries, fake)
    assert [e["label"] for e in out] == ["same_product_claim", "unsure"]  # an invented label counts as unsure


def test_no_model_leaves_everything_for_a_person():
    def down(msgs):
        raise TimeoutError
    out = insights.check([{"word": "x", "maps_to": "y", "products": []}], SimpleNamespace(invoke=down))
    assert out[0]["label"] == "unsure" and "unavailable" in out[0]["why"]


def test_a_translation_the_data_cant_show_is_left_for_the_model():
    """Only one item ever says "water": code can't tell "pani" (a translation) from a brand claim."""
    rows = ROWS + [row("Water Small", "", ["Addons"])]
    assert ("pani", "water") in {(u["word"], u["maps_to"]) for u in insights.unbacked_synonyms(rows, {"pani": ["water"]})}
