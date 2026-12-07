"""Poster carousels, formal documents (BRD / FRS / research), fonts, captions and the 40-50 s video brief."""

import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from django.urls import reverse
from pypdf import PdfReader

from core.roles import AGENT, set_role
from creative_studio import render, tasks
from creative_studio.models import ContentIdea, CreativeAsset
from creative_studio.script import clean_script, write_script

pytestmark = pytest.mark.django_db

CAROUSEL = {"cta": "Book a demo", "slides": [
    {"type": "cover", "title": "5 signs your ERP is *slow*", "body": "Swipe to check."},
    {"type": "point", "title": "Reports need an *expert*", "body": "Every decision waits."},
    {"type": "stat", "title": "faster close", "value": "60%", "body": ""},
    {"type": "quote", "title": "Priya", "body": "Numbers just answer back."},
    {"type": "point", "title": "हिंदी में *पूछो*", "body": "ERP Copilot हिंदी समझता है।"},
    {"type": "cta", "title": "See it on *your* data", "body": "15 minutes."}]}
BRD = {"title": "ERP Copilot BRD", "subtitle": "Business requirements", "meta": {"version": "0.9", "prepared_for": "Acme"},
       "sections": [{"heading": "Introduction", "level": 1, "body": "Purpose of the document."},
                    {"heading": "Scope", "level": 2, "body": "- Sales\n- Stock"},
                    {"heading": "Business requirements", "level": 1, "body": "MoSCoW.",
                     "table": {"columns": ["ID", "Requirement", "Priority"], "rows": [["BR-01", "Ask in हिंदी", "Must"], ["BR-02", "Reminders", "Should"]]}}]}


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def agent(django_user_model):
    user = django_user_model.objects.create_user("agent", "a@t.com", "pw", is_staff=True)
    set_role(user, AGENT)
    return user


def make(kind, script, fmt="portrait", **kw):
    return CreativeAsset.objects.create(kind=kind, format=fmt, title="ERP Copilot", brief="b", script=script, status="draft", **kw)


def test_carousel_renders_every_slide_as_a_poster(remotion):
    from PIL import Image

    from creative_studio.tests.conftest import elements, spoken

    data, ext = render.render_image(make("image", clean_script("image", CAROUSEL)))
    names = sorted(zipfile.ZipFile(io.BytesIO(data)).namelist())
    assert ext == "zip" and names == [f"slide-{i:02d}.png" for i in range(1, 7)]
    first = Image.open(io.BytesIO(zipfile.ZipFile(io.BytesIO(data)).read(names[0])))
    assert first.size == (1080, 1350)
    timeline = remotion["props"]["timeline"]
    pills = [e["props"]["label"] for e in elements(timeline, "tag_pill")]
    assert pills == ["swipe →", "02 / 06", "03 / 06", "04 / 06", "05 / 06", "06 / 06"]
    [counter] = elements(timeline, "chart")
    assert counter["props"]["kind"] == "number" and counter["props"]["items"][0]["value"] == 60
    assert counter["props"]["unit"] == "%"
    words = spoken(timeline)
    assert "“Numbers" in words and "Book" in words  # the quote, and the CTA button card
    styled = {w["text"]: w["style"] for s in timeline["scenes"] for e in s["elements"] if e["type"] == "text_line"
              for w in e["props"]["words"]}
    assert styled["slow"] == "highlight" and styled["expert"] == "bold"  # cover: highlight box; points: highlighter
    stills = [int(f) for f in remotion["frames"]]
    assert stills == sorted(stills) and len(stills) == 6  # one still per slide, each after its words landed


def test_old_single_images_still_render_as_one_poster(remotion):
    data, ext = render.render_image(make("image", {"headline": "Hello there", "subtext": "s", "cta": "Go"}, "square"))
    assert ext == "png"


def test_slide_views_and_linkedin_pdf(client, agent, remotion):
    a = make("image", clean_script("image", CAROUSEL))
    tasks.run_render(a.pk)
    client.force_login(agent)
    html = client.get(reverse("creative_studio:asset", args=[a.pk])).content.decode()
    assert html.count("/slide/") >= 6 and "LinkedIn carousel" in html
    assert client.get(reverse("creative_studio:slide", args=[a.pk, 6]))["Content-Type"] == "image/png"
    assert client.get(reverse("creative_studio:slide", args=[a.pk, 7])).status_code == 404
    pdf = client.get(reverse("creative_studio:carousel-pdf", args=[a.pk]))
    assert pdf["Content-Type"] == "application/pdf" and len(PdfReader(io.BytesIO(pdf.content)).pages) == 6


def test_formal_document_has_title_page_contents_numbering_and_tables():
    data, _ = render.render_pdf(make("pdf", clean_script("pdf", BRD), "a4", doc_type="brd"))
    reader = PdfReader(io.BytesIO(data))
    text = "\n".join(p.extract_text() for p in reader.pages)
    assert len(reader.pages) == 3  # title page, contents, content
    assert "BUSINESS REQUIREMENTS DOCUMENT" in text and "Contents" in text and "Prepared for" in text and "Acme" in text
    assert "1  Introduction" in text and "1.1  Scope" in text and "2  Business requirements" in text and "BR-01" in text
    assert "Page 3 of 3" in text


def test_research_paper_has_abstract_and_references():
    script = clean_script("pdf", {"title": "AI in SME ERP", "abstract": "We interviewed 12 firms.",
                                  "sections": [{"heading": "Findings", "body": "Time fell."}], "references": ["Patel (2025). Notes."]})
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(render.render_pdf(make("pdf", script, "a4", doc_type="research"))[0])).pages)
    assert "Abstract" in text and "We interviewed 12 firms." in text and "[1]" in text and "References" in text


def test_document_prompt_follows_the_doc_type():
    a = make("pdf", {}, "a4", doc_type="frs")
    with patch("creative_studio.script.complete_json", return_value=BRD) as llm:
        write_script(a)
    assert "Functional Requirements Specification" in llm.call_args.args[0] and "Business documents" in llm.call_args.args[0]
    v = make("video", {}, "story")
    with patch("creative_studio.script.complete_json", return_value={"scenes": [{"beat": "hook", "voiceover": "b"}]}) as llm:
        write_script(v)
    assert "40-50 second" in llm.call_args.args[0] and "kinetic typography" in llm.call_args.args[0]


def test_editors_round_trip_slides_and_tables(client, agent):
    client.force_login(agent)
    img = make("image", clean_script("image", CAROUSEL))
    client.post(reverse("creative_studio:asset", args=[img.pk]), {
        "action": "save-script", "cta": "DM ERP", "slide_type_0": "cover", "slide_title_0": "New *cover*", "slide_body_0": "Body",
        "slide_value_0": "", "slide_type_1": "stat", "slide_title_1": "faster", "slide_body_1": "", "slide_value_1": "3x"})
    img.refresh_from_db()
    assert [sl["title"] for sl in img.script["slides"]] == ["New *cover*", "faster"] and img.script["cta"] == "DM ERP"

    doc = make("pdf", clean_script("pdf", BRD), "a4", doc_type="brd")
    url = reverse("creative_studio:asset", args=[doc.pk])
    html = client.get(url).content.decode()
    assert "ID | Requirement | Priority\nBR-01 | Ask in हिंदी | Must" in html
    client.post(url, {"action": "save-script", "doc_type": "frs", "title": "FRS", "meta_version": "1.1",
                      "section_heading_0": "Modules", "section_level_0": "1", "section_body_0": "",
                      "section_table_0": "ID | Requirement\nFR-01 | Login with OTP", "references": "A\nB"})
    doc.refresh_from_db()
    assert doc.doc_type == "frs" and doc.script["meta"]["version"] == "1.1" and doc.script["references"] == ["A", "B"]
    assert doc.script["sections"][0]["table"] == {"columns": ["ID", "Requirement"], "rows": [["FR-01", "Login with OTP"]]}


def test_create_and_approve_with_document_type(client, agent):
    client.force_login(agent)
    with patch.object(tasks.write_script_task, "send"):
        client.post(reverse("creative_studio:assets"), {"kind": "pdf", "doc_type": "research", "title": "Study", "brief": "b"})
        client.post(reverse("creative_studio:assets"), {"kind": "image", "title": "Tips", "brief": "b"})
        idea = ContentIdea.objects.create(title="Requirements", angle="a", kind="pdf")
        tasks.approve_idea(idea, agent, kind="pdf", fmt="", doc_type="requirements")
    assert list(CreativeAsset.objects.order_by("pk").values_list("kind", "format", "doc_type")) == [
        ("pdf", "a4", "research"), ("image", "portrait", "one_pager"), ("pdf", "a4", "requirements")]


def test_document_headings_lose_model_numbering_and_duplicate_info_sections():
    out = clean_script("pdf", {"sections": [{"heading": "Document Information", "body": "x"}, {"heading": "1 Introduction", "body": "a"},
                                            {"heading": "2.1 Scope", "level": 2, "body": "b"}, {"heading": "3. Risks", "body": "c"}]})
    assert [x["heading"] for x in out["sections"]] == ["Introduction", "Scope", "Risks"]


def test_a_too_short_video_script_is_written_again_longer():
    short = {"scenes": [{"beat": "hook", "voiceover": "Still answering leads at midnight?"}]}
    longer = {"scenes": [{"beat": "proof", "voiceover": " ".join(["word"] * 20)}] * 5}
    with patch("creative_studio.script.complete_json", side_effect=[short, longer]) as llm:
        out = write_script(make("video", {}, "story"))
    assert llm.call_count == 2 and "only 5 spoken words" in llm.call_args.args[0]
    assert sum(len(x["voiceover"].split()) for x in out["scenes"]) == 100
