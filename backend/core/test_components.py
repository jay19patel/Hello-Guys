"""Shared UI components render with the documented parameters."""

from django.template.loader import render_to_string
from django.test import RequestFactory


def _render(template, **ctx):
    return render_to_string(f"components/{template}", ctx, request=RequestFactory().get("/x/?page=2"))


def test_page_header_hides_action_for_viewers():
    assert "New thing" in _render("_page_header.html", title="T", action_url="/n/", action_label="New thing", can_edit=True)
    assert "New thing" not in _render("_page_header.html", title="T", action_url="/n/", action_label="New thing", can_edit=False)


def test_stat_card_delta_colours():
    assert "text-ok" in _render("_stat_card.html", label="Won", value=5, delta=2)
    assert "text-bad" in _render("_stat_card.html", label="Overdue", value=5, delta=2, invert=True)


def test_chart_embeds_json_and_handles_empty():
    html = _render("_chart.html", chart_id="c1", chart={"type": "bar", "labels": ["a"], "datasets": [{"label": "x", "data": [1]}]})
    assert 'id="c1-data"' in html and '<canvas id="c1"' in html
    assert "No data yet" in _render("_chart.html", chart_id="c2", chart={"labels": []})


def test_delete_button_carries_child_id():
    html = _render("_delete_button.html", action="milestone_delete", name="Launch", field="milestone_id", value=7)
    assert 'name="action" value="milestone_delete"' in html and 'name="milestone_id" value="7"' in html


def test_no_template_has_a_multiline_hash_comment():
    """{# … #} only works on one line; a multi-line one is printed on the page as text."""
    import re
    from pathlib import Path

    from django.conf import settings

    roots = [Path(settings.BASE_DIR) / "templates", *Path(settings.BASE_DIR).glob("*/templates")]
    broken = [f"{path}:{n}" for root in roots for path in root.rglob("*.html")
              for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
              if "{#" in line and "#}" not in line[line.index("{#"):]]
    assert broken == []


def test_components_do_not_leak_their_notes():
    html = _render("_delete_button.html", name="x") + _render("_chart.html", chart_id="c", chart={"type": "bar", "labels": ["a"], "datasets": [{"label": "x", "data": [1]}]})
    assert "Standard" not in html and "One chart" not in html
