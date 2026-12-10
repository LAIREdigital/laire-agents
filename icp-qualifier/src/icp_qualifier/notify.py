"""Slack notify through an incoming webhook. Never silent, never spammy.

SLACK_WEBHOOK_URL, or the icp's slack.webhook_env names another variable.
Only bad_fit and borderline post by default. One message per run, not per lead.
"""
import json
import os
import urllib.request

from .scorer import slack_text

NOTIFY = ("bad_fit", "borderline")


def _post(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status


def webhook(icp):
    return os.environ.get((icp.get("slack") or {}).get("webhook_env") or "SLACK_WEBHOOK_URL")


def digest(rows, icp, verdicts=NOTIFY):
    """rows: list of (lead, result, contact_id). Returns message text or None."""
    hits = [(l, r, cid) for l, r, cid in rows if r["verdict"] in verdicts]
    if not hits:
        return None
    portal = (icp.get("hubspot") or {}).get("portal_id")
    lines = []
    for lead, res, cid in hits:
        line = slack_text(lead, res, icp.get("client", ""))
        if portal and cid:
            line += "\nhttps://app.hubspot.com/contacts/%s/record/0-1/%s" % (portal, cid)
        lines.append(line)
    return "%d new lead(s) need a look:\n\n%s" % (len(hits), "\n\n".join(lines))


def send(text, icp, post=_post):
    url = webhook(icp)
    if not url:
        return False
    post(url, {"text": text})
    return True
