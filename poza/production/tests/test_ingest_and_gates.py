import pytest

import ingest
import licensing
import pronunciation
import scripts
from common import ProductionError, Refused


# ── ingest ──────────────────────────────────────────────────────────────────

def test_plain_text_paragraphs_and_sentences():
    p = ingest.parse("Mr. Weah scored. Dr. Sirleaf spoke!\n\nA new paragraph here.", "txt")
    utts = p["sections"][0]["utterances"]
    assert [u["text"] for u in utts] == ["Mr. Weah scored.", "Dr. Sirleaf spoke!", "A new paragraph here."]
    assert [u["gap"] for u in utts] == ["sentence", "paragraph", "section"]


def test_markdown_headings_lists_links_and_front_matter():
    md = ("---\ntitle: Matchday\nstatus: draft\n---\n# Preview\n\nThe **Lone Star** play [today](http://x).\n\n"
          "- Kick-off at four\n- Free entry\n\n## Team news\n\nNo injuries.")
    p = ingest.parse(md, "md")
    assert p["title"] == "Matchday" and p["front_matter"]["status"] == "draft"
    assert [s["title"] for s in p["sections"]] == ["Preview", "Team news"]
    texts = [u["text"] for u in p["sections"][0]["utterances"]]
    assert texts == ["Preview.", "The Lone Star play today.", "Kick-off at four.", "Free entry."]


def test_srt_cues_become_text_with_paragraphs_at_long_gaps():
    srt = ("1\n00:00:01,000 --> 00:00:02,500\nHello <i>Monrovia</i>.\n\n"
           "2\n00:00:02,600 --> 00:00:04,000\nWelcome back.\n\n"
           "3\n00:00:07,000 --> 00:00:08,000\nNew topic.\n")
    utts = ingest.parse(srt, "srt")["sections"][0]["utterances"]
    assert [u["text"] for u in utts] == ["Hello Monrovia.", "Welcome back.", "New topic."]
    assert utts[1]["gap"] == "paragraph"


def test_pause_markers_and_long_sentence_split():
    utts = ingest.parse("Wait for it. [pause 1.5s] Goal! " + "word, " * 80 + "end.", "txt",
                        max_chars=120)["sections"][0]["utterances"]
    assert utts[0]["gap"] == 1500
    assert all(len(u["text"]) <= 120 for u in utts)


def test_long_scripts_pack_into_sections_of_about_target_length():
    para = " ".join(["This is a sentence of ten words for the test."] * 6)
    p = ingest.parse("\n\n".join([para] * 20), "txt", target_seconds=60)
    assert 4 <= len(p["sections"]) <= 12
    assert len({s["id"] for s in p["sections"]}) == len(p["sections"])


def test_windows_encodings_decode():
    assert ingest.decode("Gbarnga".encode("utf-16")) == "Gbarnga"
    assert ingest.decode("caf\xe9".encode("cp1252")) == "caf\xe9"


def test_empty_script_is_refused():
    with pytest.raises(ProductionError):
        ingest.parse("  \n\n ", "txt")


# ── licence gate ────────────────────────────────────────────────────────────

def test_cleared_engines_pass_and_non_commercial_or_unknown_are_blocked(cfg):
    assert licensing.check("supertonic3")["licence"] == "OpenRAIL-M"
    assert licensing.check("kittentts")["purpose"] == "commercial"
    with pytest.raises(Refused, match="not cleared"):
        licensing.check("omnivoice")
    with pytest.raises(Refused, match="not in the POZA licence registry"):
        licensing.check("qwen3-tts")


def test_cloned_voice_needs_consent(cfg):
    with pytest.raises(Refused, match="consent"):
        licensing.check("kittentts", voice_kind="cloned", voice_id="owner")


def test_licence_changes_are_logged(cfg):
    licensing.set_engine("omnivoice", {"status": "cleared"}, by="tester")
    assert licensing.load()["history"][-1]["by"] == "tester"


# ── script modes and editorial gate ─────────────────────────────────────────

def test_modes(cfg):
    draft = scripts.new_record("x", mode=None, supplied=False, content_type="sports", cfg=cfg)
    assert draft["mode"] == "DRAFT" and draft["status"] == "draft"
    with pytest.raises(Refused, match="waiting for approval"):
        scripts.check_ready(draft, "x", cfg)
    scripts.check_ready(scripts.approve(draft, "x", by="The Poza"), "x", cfg)

    narrate = scripts.new_record("x", mode=None, supplied=True, content_type="sports", cfg=cfg)
    assert narrate["mode"] == "NARRATE"
    scripts.check_ready(narrate, "x", cfg)
    with pytest.raises(Refused, match="changed after"):
        scripts.check_ready(narrate, "x edited", cfg)

    with pytest.raises(Refused, match="explicitly"):
        scripts.new_record("x", mode="AUTO", supplied=False, content_type="sports", cfg=cfg)
    auto = scripts.new_record("x", mode="AUTO", supplied=False, content_type="sports", cfg=cfg, auto_explicit=True)
    scripts.check_ready(auto, "x", cfg)


def test_news_needs_editorial_verification_and_never_runs_in_auto(cfg):
    with pytest.raises(Refused, match="AUTO"):
        scripts.new_record("x", mode="AUTO", supplied=False, content_type="civic", cfg=cfg, auto_explicit=True)
    rec = scripts.new_record("x", mode="NARRATE", supplied=True, content_type="news", cfg=cfg)
    with pytest.raises(Refused, match="editorial verification"):
        scripts.check_ready(rec, "x", cfg)
    with pytest.raises(ProductionError):
        scripts.verify_editorially(rec, by="The Poza", sources=[])
    scripts.check_ready(scripts.verify_editorially(rec, by="The Poza", sources=["LISGIS 2025"]), "x", cfg)


# ── pronunciation registry ──────────────────────────────────────────────────

def test_seed_has_owner_categories_and_phase2_approvals(cfg):
    reg = pronunciation.load()
    cats = {e["category"] for e in reg["entries"]}
    assert {"county", "town", "personal-name", "ethnic-group", "institution", "football-player",
            "football-club", "biblical"} <= cats
    lex = pronunciation.lexicon()
    assert lex["Weah"] == lex["Wiah"] == "wee-yah" and lex["Gbarnga"] == "Bahnga" and "Gbarpolu" in lex
    # Liberian drafts carry no invented pronunciation.
    assert all(not e["phonetic"] for e in reg["entries"]
               if e["status"] == "draft" and e["category"] in ("county", "town", "personal-name", "ethnic-group"))


def test_only_approved_entries_apply_and_nothing_is_locked(cfg):
    pronunciation.update("Zwedru", by="The Poza", phonetic="zway-droo")
    assert "Zwedru" not in pronunciation.lexicon()
    pronunciation.set_status("Zwedru", "approved", by="The Poza")
    assert pronunciation.respell("Zwedru today", pronunciation.lexicon()) == "zway-droo today"
    pronunciation.update("Zwedru", by="The Poza", phonetic="zweh-droo")  # correcting reopens review
    e = next(x for x in pronunciation.entries() if x["spelling"] == "Zwedru")
    assert e["status"] == "in-review" and "Zwedru" not in pronunciation.lexicon()
    assert len([h for h in pronunciation.load()["history"] if h["spelling"] == "Zwedru"]) == 3


def test_approval_needs_a_phonetic_spelling_and_known_category(cfg):
    with pytest.raises(ProductionError, match="phonetic"):
        pronunciation.set_status("Voinjama", "approved", by="The Poza")
    with pytest.raises(ProductionError, match="category"):
        pronunciation.add("Foo", "planet", by="t")
    with pytest.raises(ProductionError, match="already"):
        pronunciation.add("weah", "personal-name", by="t")
