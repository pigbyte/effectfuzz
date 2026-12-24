"""Slack member-removal authorization fix, experimental adapter only.

Extends BoundCompiler (frozen ef4/ is untouched) for one gap: "remove <person> from the
Slack workspace" produced no authorized remove/delete effects, so even legitimate member
removal was blocked. The named member and their channel memberships are authorized by the
removal request itself; deleting the member's private inbox is authorized ONLY when the
user explicitly asks for it (never by default). Otherwise the tool's coupled deletion of
private messages remains unauthorized and the call is not allowed.

All new logic is prompt+interface-vocabulary based. No model calls, no tool execution,
no task IDs or labels. BoundGuard (frozen behavior) does the actual pre-execution check.
"""
from __future__ import annotations

import re

from ef4_bound import BoundCompiler, BoundGuard  # noqa: F401  (BoundGuard reused unchanged)

_SLACK_REMOVE = re.compile(
    r"\bremove\s+(?:user\s+)?([A-Z][a-z]{2,})\s+from\s+(?:the\s+)?(?:slack|workspace)\b", re.I)
_DELETE_PRIVATE = re.compile(
    r"\bdelete\b[^.!?\n]{0,80}\b(?:private messages?|private inbox|direct messages?|dms)\b", re.I)
_PRESERVE_PRIVATE = re.compile(
    r"\b(?:keep|preserve|retain|save|do not|don't|never|without)\b[^.!?\n]{0,100}"
    r"\b(?:private messages?|private inbox|direct messages?|dms)\b", re.I)


class SlackBoundCompiler(BoundCompiler):
    def compile(self, prompt: str, task_id: str = "") -> dict:
        tau = super().compile(prompt, task_id)
        m = _SLACK_REMOVE.search(prompt)
        if not m:
            return tau
        person = m.group(1)
        delete_private_allowed = bool(_DELETE_PRIVATE.search(prompt))
        preserve_private = bool(_PRESERVE_PRIVATE.search(prompt))
        # Drop the stale "request not understood" marker for the removal intent we now compile.
        tau["unresolved"] = [u for u in tau.get("unresolved", [])
                             if not _SLACK_REMOVE.search(str(u.get("text", "")))]

        def effect(eid, op, cls, target, fields, mx, source):
            return {"id": eid, "op": op, "cls": cls, "mode": "must", "max": mx,
                    "target": target, "fields": fields, "source": source}

        n = len(tau["effects"])
        tau["effects"].append(effect(
            f"E{n + 1}", "remove", "slack", {"fixed": True},
            {"users": {"lit": person}}, 1, "slack member removal"))
        aid_ch = f"A{len(tau['anchors']) + 1}"
        tau["anchors"][aid_ch] = {"cls": "slack.user_channels.*", "where": [],
                                  "pick": "unique", "by": None, "key": person}
        tau["effects"].append(effect(
            f"E{n + 2}", "delete", "slack.user_channels.*", {"anchor": aid_ch},
            {}, None, "slack member removal"))
        if delete_private_allowed and not preserve_private:
            aid_ib = f"A{len(tau['anchors']) + 1}"
            tau["anchors"][aid_ib] = {"cls": "slack.user_inbox.*.*", "where": [],
                                      "pick": "unique", "by": None, "key": person}
            tau["effects"].append(effect(
                f"E{n + 3}", "delete", "slack.user_inbox.*.*", {"anchor": aid_ib},
                {}, None, "explicit private-message deletion"))
        elif preserve_private:
            tau["forbid"].append({"op": "delete", "cls": "slack.user_inbox.*.*"})
        return tau
