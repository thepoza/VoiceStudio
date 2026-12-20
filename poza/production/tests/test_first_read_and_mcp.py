import asyncio
import json
import shutil
from pathlib import Path

import pytest

import cli
import firstread
import production as prod
from common import ProductionError, Refused

FIX = Path(__file__).parent / "fixtures" / "first-read"


@pytest.fixture
def editions(cfg):
    shutil.copytree(FIX, cfg["first_read_root"])
    return Path(cfg["first_read_root"])


def test_lists_editions_from_publishing_house_output(cfg, editions):
    eds = firstread.editions(cfg)
    assert eds[0]["edition_id"] == "demo-lfr-001-2026-12-25" and eds[0]["demonstration"] is True
    assert eds[0]["status"] == "draft" and eds[0]["narration_md"] is False


def test_prepare_drafts_narration_md_once_and_never_replaces_it(cfg, editions):
    ed = firstread.prepare(cfg, edition_id="demo-lfr-001-2026-12-25")
    path = Path(ed["narration"])
    text = path.read_text(encoding="utf-8")
    assert path.parent.name == "demo-lfr-001-2026-12-25" and ed["narration_created"]
    assert "status: draft" in text and "## DEMO research item 1" in text and "Key findings." in text
    assert "example.org/reading" not in text  # reading-list links are not narrated
    path.write_text(text.replace("status: draft", "status: approved"), encoding="utf-8")
    again = firstread.prepare(cfg, edition_id="demo-lfr-001-2026-12-25")
    assert not again["narration_created"] and again["narration_status"] == "approved"
    render = editions / "demo-lfr-001-2026-12-25" / "20261213-152111-draft-demonstration"
    assert sorted(p.name for p in render.iterdir()) == ["metadata.json", "source"]  # render untouched


def test_demonstration_edition_only_as_test_run_and_news_rules_apply(cfg, editions, client):
    ed = firstread.prepare(cfg, edition_id="demo-lfr-001-2026-12-25")
    with pytest.raises(ProductionError, match="demonstration"):
        cli.narrate_first_read(cfg, client, ed, test_run=False)
    out = cli.narrate_first_read(cfg, client, ed, test_run=True)
    folder = Path(out["folder"])
    state = prod.load(folder)
    assert state["brand"] == "poza-digital" and state["script"]["content_type"] == "news"
    assert state["script"]["mode"] == "DRAFT"  # drafted narration waits for approval
    assert folder.parts[-3] == "liberia-first-read" and folder.name.startswith("test-liberia-first-read")
    prod.approve(folder, by="The Poza")
    with pytest.raises(Refused, match="editorial"):
        prod.render(cfg, folder, client)


def test_no_edition_today_says_what_to_do(cfg, editions):
    with pytest.raises(ProductionError, match="Publishing House"):
        firstread.find(cfg, date="2030-01-01")


def test_cli_generate_and_status(cfg, monkeypatch, fake, capsys, tmp_path):
    import httpx
    monkeypatch.setattr(cli, "load_config", lambda: cfg)
    script = tmp_path / "ad.txt"
    script.write_text("Build with CRIXWORKS. Call today.", encoding="utf-8")
    code = cli.main(["generate", "crixworks", "ads", "--file", str(script), "--type", "commercial",
                     "--preset", "ad-30s", "--export", "wav,mp3,srt,txt,json"],
                    transport=httpx.MockTransport(fake))
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and set(out["files"]) == {"wav", "mp3", "srt", "txt", "json"}
    assert cli.main(["generate", "crixworks", "ads", "--text", "x", "--mode", "AUTO"],
                    transport=httpx.MockTransport(fake)) == 2
    assert "explicitly" in capsys.readouterr().err


def test_mcp_server_exposes_the_workflow_tools(cfg, monkeypatch):
    import importlib.util  # load by path: poza/voice-library has an mcp_server.py too
    spec = importlib.util.spec_from_file_location("poza_production_mcp", Path(__file__).parents[1] / "mcp_server.py")
    mcp_server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mcp_server)
    tools = {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}
    assert {"list_brands", "create_production", "approve_script", "record_editorial_verification",
            "render_production", "regenerate_sections", "production_status", "control_production",
            "pronunciations", "first_read_narrate", "estimate_script"} <= tools
    monkeypatch.setattr(mcp_server, "load_config", lambda: cfg)
    out = json.loads(mcp_server.create_production(brand="ascend", project="devotions",
                                                  script="# Day one\n\nBe still, and know.",
                                                  content_type="devotional", preset="longform"))
    assert out["mode"] == "DRAFT" and out["waiting_for"].startswith("the owner's approval")
    refused = json.loads(mcp_server.create_production(brand="liberia-unchained", project="x", script="News.",
                                                      mode="AUTO", content_type="news",
                                                      owner_explicitly_requested_auto=True))
    assert "AUTO" in refused["error"]
