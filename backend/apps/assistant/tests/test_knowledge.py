"""Nexus can search the User Guide and the product documents."""

import json
from pathlib import Path

import pytest
from apps.assistant import knowledge

KNOWLEDGE = Path(knowledge.__file__).parent


def titles(query, **kw):
    return [hit["title"] for hit in knowledge.search(query, **kw)]


def test_both_corpora_are_present_and_well_formed():
    for name in ("guide.json", "docs.json"):
        chunks = json.loads((KNOWLEDGE / name).read_text())
        assert len(chunks) > 100, name
        for chunk in chunks:
            assert {"id", "kind", "title", "url", "text"} <= chunk.keys()
            assert chunk["title"].strip() and chunk["text"].strip()
    ids = [
        c["id"]
        for n in ("guide.json", "docs.json")
        for c in json.loads((KNOWLEDGE / n).read_text())
    ]
    assert len(ids) == len(set(ids)), "chunk ids must be unique"


def test_guide_links_point_into_the_user_guide():
    guide = json.loads((KNOWLEDGE / "guide.json").read_text())
    assert all(c["url"].startswith("/user-guide") for c in guide)
    kinds = {c["kind"] for c in guide}
    assert {
        "Screen guide",
        "Worked scenario",
        "Calculation",
        "Total",
        "Glossary",
        "Workflow",
    } <= kinds


@pytest.mark.parametrize(
    "query,expected",
    [
        ("how are net sales calculated", "Sales, returns and net sales"),
        ("how is cash over short calculated", "Over / Short"),
        ("what is a store day", "Store Day"),
        ("tax rate check tolerance", "Tax rate check on a transaction"),
        ("how do I handle a missing tender", "Missing tender vs unknown tender"),
    ],
)
def test_how_to_and_calculation_questions_find_the_right_page(query, expected):
    assert expected in titles(query, k=3)


def test_a_named_total_code_leads_with_its_definition():
    assert titles("what does CASH_OVER_SHORT mean")[0] == "Cash over/short (CASH_OVER_SHORT)"


def test_total_definitions_do_not_crowd_out_explanations():
    top = knowledge.search("how is cash over short calculated", k=3)
    assert any(hit["kind"] != "Total" for hit in top[:2])


def test_product_documents_are_searchable():
    kinds = {hit["kind"] for hit in knowledge.search("finance posting boundary ledger ownership")}
    assert "Documentation" in kinds


@pytest.mark.parametrize("query", ["", "   ", "hello", "why is the sky blue", "?!"])
def test_unrelated_or_empty_queries_return_nothing(query):
    assert knowledge.search(query) == []


def test_results_are_ranked_and_limited():
    hits = knowledge.search("store day totals audit", k=3)
    assert len(hits) <= 3
    assert [h["score"] for h in hits] == sorted((h["score"] for h in hits), reverse=True)


def test_excerpt_is_bounded_at_a_word_boundary():
    chunk = {"text": "word " * 500}
    text = knowledge.excerpt(chunk, limit=100)
    assert len(text) <= 101 and text.endswith("…")


def test_internal_test_logs_and_parity_studies_are_not_in_the_corpus():
    docs = json.loads((KNOWLEDGE / "docs.json").read_text())
    assert not any("RESA" in c["id"] or "EXECUTION" in c["id"] for c in docs)
