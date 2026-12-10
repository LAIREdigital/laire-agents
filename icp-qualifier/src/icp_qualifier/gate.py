"""Fit gate: pass, fail, or unknown, checked once per contact.

Built for the higher ed spec (Accelo 14498). Rules decide what they can for
free. Only contacts the rules leave unknown reach the agent. A contact gets at
most two agent runs (before and after enrichment), then goes to a person.

Pure functions. The HubSpot and model calls live in other modules.
"""
import datetime
import json

PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"
MAX_RUNS = 2

# Rule order is the order reasons are written in ICP Fit Reason.
RULES = ("entity_type", "institution_type", "revenue", "country", "email")


def _s(value):
    return str(value or "").strip()


def _low(items):
    return [str(i).lower() for i in items or []]


def _money(value):
    t = _s(value).replace(",", "").replace("$", "")
    if not t:
        return None
    try:
        return float(t)
    except ValueError:
        return None


def _domain(email):
    email = _s(email).lower()
    return email.rsplit("@", 1)[1] if "@" in email else ""


def rule_entity_type(lead, cfg):
    c = cfg.get("entity_type", {})
    v = _s(lead.get("entity_type"))
    if not v:
        return UNKNOWN, "Entity Type blank"
    if v.lower() in _low(c.get("pass")):
        return PASS, "Entity Type " + v
    if v.lower() in _low(c.get("fail")):
        return FAIL, "Entity Type " + v
    return UNKNOWN, "Entity Type " + v + " not in rules"


def rule_institution_type(lead, cfg):
    c = cfg.get("institution_type", {})
    v = _s(lead.get("institution_type"))
    if not v:
        return UNKNOWN, "Institution type not confirmed"
    low = v.lower()
    if any(k in low for k in _low(c.get("fail_keywords"))):
        return FAIL, "Institution type " + v
    if low in _low(c.get("pass")):
        return PASS, "Institution type " + v
    if low in _low(c.get("fail")):
        return FAIL, "Institution type " + v
    return UNKNOWN, "Institution type " + v + " not in rules"


def rule_revenue(lead, cfg):
    floor = cfg.get("revenue", {}).get("min")
    if floor is None:
        return PASS, "No revenue rule"
    v = _money(lead.get("revenue"))
    if v is None:
        return UNKNOWN, "No revenue figure"
    if v >= floor:
        return PASS, "Revenue $%s" % format(int(v), ",")
    return FAIL, "Revenue $%s under $%s" % (format(int(v), ","), format(int(floor), ","))


def rule_country(lead, cfg):
    allowed = _low(cfg.get("country", {}).get("pass"))
    if not allowed:
        return PASS, "No country rule"
    v = _s(lead.get("country"))
    if not v:
        return UNKNOWN, "Country unknown"
    if v.lower() in allowed:
        return PASS, "Country " + v
    return FAIL, "Country " + v + " outside ICP"


def rule_email(lead, cfg):
    c = cfg.get("email", {})
    email = _s(lead.get("email")).lower()
    d = _domain(email)
    if not d:
        return UNKNOWN, "No email"
    for key, label in (("free_domains", "Free mail"), ("disposable_domains", "Disposable email"),
                       ("spam_domains", "Known spam domain")):
        if d in _low(c.get(key)):
            return FAIL, "%s: %s" % (label, d)
    local = email.split("@", 1)[0]
    if local in _low(c.get("role_prefixes")) and not lead.get("company_matched"):
        return UNKNOWN, "Role address with no company match: " + email
    return PASS, "Institutional domain " + d


CHECKS = {
    "entity_type": rule_entity_type,
    "institution_type": rule_institution_type,
    "revenue": rule_revenue,
    "country": rule_country,
    "email": rule_email,
}


def check(lead, cfg):
    """Apply every rule. Any fail is fail, all pass is pass, otherwise unknown.

    Returns {result, reasons, source, confidence, rules}. rules maps each rule
    to its own outcome so the agent prompt and the audit trail can see it.
    """
    rules = cfg.get("rules", {})
    per = {name: CHECKS[name](lead, rules) for name in RULES}
    fails = [r for o, r in per.values() if o == FAIL]
    unknowns = [r for o, r in per.values() if o == UNKNOWN]
    if fails:
        result, reasons = FAIL, fails
    elif unknowns:
        result, reasons = UNKNOWN, unknowns
    else:
        result, reasons = PASS, [r for _, r in per.values()]
    conf = "high" if result != UNKNOWN else ("medium" if len(unknowns) == 1 else "low")
    return {"result": result, "reasons": reasons, "source": "rules", "confidence": conf,
            "rules": {k: v[0] for k, v in per.items()}}


def step1(lead, cfg):
    """Workflow step 1, no agent credits.

    A company ICP flag already set is copied as is. Otherwise run the rules.
    """
    flag = _s(lead.get("company_icp_result")).lower()
    if flag in (PASS, FAIL):
        return {"result": flag, "reasons": ["Copied from company ICP flag"], "source": "rules",
                "confidence": "high", "rules": {}}
    return check(lead, cfg)


def eligible(contact, go_live):
    """Entry gate. contact has createdate (ISO or ms), icp_fit_result,
    is_customer, open_deal. Returns (ok, why_not)."""
    if _s(contact.get("icp_fit_result")):
        return False, "already checked"
    if contact.get("is_customer"):
        return False, "customer contact"
    if contact.get("open_deal"):
        return False, "on an open deal"
    created = _date(contact.get("createdate"))
    if go_live and (created is None or created < _date(go_live)):
        return False, "created before go-live"
    return True, ""


def _date(value):
    t = _s(value)
    if not t:
        return None
    if t.isdigit():
        return datetime.datetime.utcfromtimestamp(int(t) / 1000).date()
    try:
        return datetime.date.fromisoformat(t[:10])
    except ValueError:
        return None


def next_step(result, run_count, enriched):
    """What happens after a result. run_count = agent runs already used.

    pass -> marketing, fail -> non_marketing, unknown -> agent, enrichment or review.
    """
    if result == PASS:
        return "marketing"
    if result == FAIL:
        return "non_marketing"
    if run_count >= MAX_RUNS:
        return "review_queue"
    if run_count == 0:
        return "agent"
    return "agent" if enriched else "enrichment"


def run(lead, cfg, agent=None, enrich=None, run_count=0):
    """Full pipeline for one contact. agent(lead, cfg, rule_result) and
    enrich(lead) are injected. Never more than MAX_RUNS agent calls in total,
    counting runs already spent before this call."""
    res = step1(lead, cfg)
    enriched = False
    while True:
        step = next_step(res["result"], run_count, enriched)
        if step in ("marketing", "non_marketing", "review_queue"):
            break
        if step == "enrichment":
            if enrich is None:
                step = "review_queue"
                break
            lead = enrich(lead)
            enriched = True
            res = dict(check(lead, cfg), source="enrichment")
            continue
        if agent is None:
            step = "review_queue"
            break
        run_count += 1
        res = agent(lead, cfg, res)
    return dict(res, next=step, run_count=run_count)


def props(res, today=None):
    """Contact properties to write. Names match the spec output table."""
    today = today or datetime.date.today().isoformat()
    return {
        "icp_fit_result": res["result"],
        "icp_fit_reason": "\n".join(res["reasons"])[:1000],
        "icp_fit_source": res["source"],
        "icp_checked_date": today,
        "icp_run_count": str(res.get("run_count", 0)),
        "icp_confidence": res["confidence"],
    }


def parse_agent_reply(text, fallback):
    """Agent output is JSON {result, reason, confidence}. Bad output keeps the
    rule result. A fail needs evidence: a fail with no reason becomes unknown."""
    try:
        out = json.loads(text)
        r = out["result"]
        if r not in (PASS, FAIL, UNKNOWN):
            raise ValueError(r)
        reason = _s(out.get("reason"))
        if r == FAIL and not reason:
            r = UNKNOWN
        conf = out.get("confidence") if out.get("confidence") in ("high", "medium", "low") else "low"
        return {"result": r, "reasons": [reason or "Agent gave no reason"] + fallback["reasons"],
                "source": "agent", "confidence": conf, "rules": fallback.get("rules", {})}
    except (KeyError, ValueError, TypeError):
        return dict(fallback, source="agent", confidence="low")
