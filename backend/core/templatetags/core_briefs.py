from __future__ import annotations

from django import template

from core import briefs as core_briefs
from core.roles import AGENT, has_role

register = template.Library()


@register.inclusion_tag("components/_briefs_card.html", takes_context=True)
def briefs_card(context, obj, button_label: str = "Generate Brief"):
    """Render linked Briefs & Plans plus a 1-click brief generator for a record."""
    if obj is None or getattr(obj, "pk", None) is None:
        return {"target_key": ""}

    target_key = core_briefs.model_key_for(obj)
    if target_key not in core_briefs.ALLOWED_BRIEF_TARGETS:
        return {"target_key": ""}

    request = context.get("request")
    if "can_edit" in context:
        editable = bool(context["can_edit"])
    elif request is not None and getattr(request, "user", None) is not None:
        editable = has_role(request.user, AGENT)
    else:
        editable = False

    return {
        "target_key": target_key,
        "object_id": str(obj.pk),
        "briefs": list(core_briefs.briefs_for(obj, limit=5)),
        "button_label": button_label,
        "can_edit": editable,
    }
