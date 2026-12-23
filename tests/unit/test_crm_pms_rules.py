"""Pure-logic regression tests: transcript parsing and derived project health."""

from datetime import date

from app.modules.crm.services.meeting_service import TranscriptParser
from app.modules.pms.services.pms_service import derive_health


def test_vtt_multiline_cue_stays_one_segment() -> None:
    vtt = (
        "WEBVTT\n\n1\n00:00:01.000 --> 00:00:04.000\n<v Priya>Hello team\nsecond line\n\n"
        "2\n00:00:05.000 --> 00:00:07.000\nRahul: ok\nand more\n"
    )
    segs = TranscriptParser().parse(vtt)
    assert [(s["speaker"], s["text"]) for s in segs] == [
        ("Priya", "Hello team second line"),
        ("Rahul", "ok and more"),
    ]


def test_heading_labels_are_not_speakers() -> None:
    segs = TranscriptParser().parse("Priya: hi\nNote: send deck\nRahul: sure")
    assert [s["speaker"] for s in segs] == ["Priya", "Rahul"]


def test_derive_health() -> None:
    today = date(2026, 12, 17)

    def h(**kw: object) -> str:
        args: dict[str, object] = {
            "manual": "on_track",
            "project_due": None,
            "total": 0,
            "done": 0,
            "overdue": 0,
            "today": today,
        }
        args.update(kw)
        return derive_health(**args)  # type: ignore[arg-type]

    assert h(manual="at_risk") == "at_risk"  # no tasks: keep the manual value
    assert h(total=6, done=1, overdue=1) == "at_risk"
    assert h(total=4, done=1, overdue=1) == "delayed"  # a third of open work is late
    assert h(total=3, done=3) == "completed"
    assert h(total=3, done=1, project_due=date(2026, 12, 1)) == "delayed"
    assert h(manual="completed", project_due=date(2026, 12, 1)) == "completed"


def test_chat_handoff_ownership() -> None:
    from types import SimpleNamespace

    import pytest
    from app.core.permissions import AuthenticatedPrincipal, UserRole
    from app.modules.conversations.exceptions import HandoffStateError
    from app.modules.conversations.services import ConversationsService

    check = ConversationsService._ensure_not_owned_by_other
    owned = SimpleNamespace(human_mode=True, handled_by_id=1)
    agent2 = AuthenticatedPrincipal(user_id=2, username="b", role=UserRole.AGENT)
    with pytest.raises(HandoffStateError):
        check(owned, agent2)  # type: ignore[arg-type]
    check(owned, AuthenticatedPrincipal(user_id=1, username="a", role=UserRole.AGENT))  # type: ignore[arg-type]
    check(owned, AuthenticatedPrincipal(user_id=3, username="c", role=UserRole.ADMIN))  # type: ignore[arg-type]
    check(SimpleNamespace(human_mode=False, handled_by_id=1), agent2)  # type: ignore[arg-type]
