import argparse
import json
import os
import sys

from . import evals, gate, hubspot, notify, score_lead, slack_text
from .model import gate_agent, refine

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
MAPPING = os.path.join(ROOT, "hubspot_mapping.json")


def _prompt(name="system.md"):
    return open(os.path.join(ROOT, "prompts", name)).read()


def cmd_gate(a):
    with open(a.icp) as f:
        cfg = json.load(f)
    with open(a.lead) as f:
        lead = json.load(f)
    agent = gate_agent(_prompt("gate.md")) if os.environ.get("ANTHROPIC_API_KEY") else None
    res = gate.run(lead, cfg, agent=agent, run_count=a.run_count)
    print(json.dumps(dict(res, props=gate.props(res)), indent=2))
    return 0


def cmd_gate_run(a, call=hubspot._call):
    cfg = load_icp(icp_dir(a.icp_dir), a.icp_name)
    rows = hubspot.gate_contacts(a.days, cfg, a.limit, call=call)
    agent = gate_agent(_prompt("gate.md")) if a.agent and os.environ.get("ANTHROPIC_API_KEY") else None
    if a.agent and agent is None:
        print("No ANTHROPIC_API_KEY, agent off. Unknowns go to review.", file=sys.stderr)
    counts, runs = {}, 0
    for r in rows:
        ok, why = gate.eligible(r, cfg.get("go_live"))
        if not ok:
            counts["skipped"] = counts.get("skipped", 0) + 1
            print("%s | %s | skipped, %s" % (r["id"], r["lead"].get("email") or "no email", why))
            continue
        res = gate.run(r["lead"], cfg, agent=agent, run_count=r["run_count"])
        runs += res["run_count"] - r["run_count"]
        counts[res["result"]] = counts.get(res["result"], 0) + 1
        print("%s | %s | %s | %s | %s | %s" % (
            r["id"], r["lead"].get("email") or "no email", res["result"], res["source"],
            res["next"], "; ".join(res["reasons"])))
    print("\nChecked %d contacts from the last %d days. pass %d, fail %d, unknown %d, skipped %d. "
          "Agent runs %d. Report only, nothing written." % (
              len(rows), a.days, counts.get("pass", 0), counts.get("fail", 0),
              counts.get("unknown", 0), counts.get("skipped", 0), runs))
    return 0


def icp_dir(arg=None):
    return arg or os.environ.get("ICP_DIR") or os.path.join(os.getcwd(), "icps")


def list_icps(d):
    if not os.path.isdir(d):
        return []
    return sorted(f[:-5] for f in os.listdir(d) if f.endswith(".json"))


def load_icp(d, name):
    path = os.path.join(d, name if name.endswith(".json") else name + ".json")
    if not os.path.isfile(path):
        raise SystemExit("No saved ICP '%s' in %s. Saved: %s" % (name, d, ", ".join(list_icps(d)) or "none"))
    with open(path) as f:
        return json.load(f)


def cmd_score(a):
    with open(a.icp) as f:
        icp = json.load(f)
    with open(a.lead) as f:
        lead = json.load(f)
    result = refine(lead, icp, score_lead(lead, icp), _prompt())
    print(json.dumps(result, indent=2))
    print(slack_text(lead, result, icp.get("client", "")))
    return 0


def cmd_eval(a):
    with open(a.icp) as f:
        icp = json.load(f)
    with open(a.labeled) as f:
        cases = json.load(f)
    rep = evals.agreement(cases, icp, strict=not a.loose)
    print(json.dumps(rep, indent=2))
    ok = rep["agreement"] >= a.target
    print("\nAgreement %s%% on %d cases, target %s%%: %s" % (
        rep["agreement"], rep["cases"], a.target, "PASS" if ok else "BELOW TARGET"))
    return 0 if ok else 1


def cmd_run(a, call=hubspot._call, post=notify._post):
    icp = load_icp(icp_dir(a.icp_dir), a.icp_name)
    with open(MAPPING) as f:
        mapping = json.load(f)
    if a.write and not mapping.get("approved"):
        print("Write blocked: hubspot_mapping.json is not approved.", file=sys.stderr)
        return 2
    contacts = hubspot.search_recent(a.days, a.source, a.limit, call=call)
    companies = hubspot.company_props([c["id"] for c in contacts], call=call)
    counts = {"good_fit": 0, "borderline": 0, "bad_fit": 0}
    written = skipped = customers = 0
    scored = []
    for c in contacts:
        if hubspot.is_customer(c, companies.get(c["id"])):
            customers += 1
            continue
        lead = hubspot.to_lead(c, companies.get(c["id"]))
        result = refine(lead, icp, score_lead(lead, icp), _prompt())
        counts[result["verdict"]] += 1
        scored.append((lead, result, c["id"]))
        note = ""
        if a.write:
            held = hubspot.already_set(c, mapping)
            props = hubspot.build_props(result, mapping)
            if held:
                skipped += 1
                note = "  [skipped, already set: %s]" % ", ".join(held)
            elif props:
                hubspot.write_props(c["id"], props, call=call)
                written += 1
                note = "  [wrote %s]" % json.dumps(props)
        print("%s | %s | %s | score %s | %s%s" % (
            c["id"], lead.get("email") or "no email", result["verdict"], result["score"],
            "; ".join(result["reasons"]) or "matches ICP", note))
    print("\nChecked %d contacts from the last %d days. good %d, maybe %d, bad %d, customers skipped %d.%s" % (
        len(contacts) - customers, a.days, counts["good_fit"], counts["borderline"], counts["bad_fit"], customers,
        " Wrote %d, skipped %d." % (written, skipped) if a.write else " Report only, nothing written."))
    if a.notify:
        text = notify.digest(scored, icp)
        if text is None:
            print("Slack: nothing to flag.")
        elif notify.send(text, icp, post=post):
            print("Slack: posted digest.")
        else:
            print("Slack: no webhook set (SLACK_WEBHOOK_URL), digest not sent.", file=sys.stderr)
    return 0


def main(argv=None, call=hubspot._call, post=notify._post):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "run":
        p = argparse.ArgumentParser(prog="icp_qualifier run")
        p.add_argument("--icp-name", required=True, help="saved ICP name, file in the ICP folder")
        p.add_argument("--icp-dir", help="folder of saved ICP json files (default ./icps or $ICP_DIR)")
        p.add_argument("--days", type=int, default=7, help="contacts created in the last N days")
        p.add_argument("--source", help="HubSpot Original Source, e.g. PAID_SOCIAL")
        p.add_argument("--limit", type=int, default=100)
        p.add_argument("--write", action="store_true", help="write verdicts to HubSpot (needs approved mapping)")
        p.add_argument("--notify", action="store_true", help="post one Slack digest of bad and borderline leads")
        return cmd_run(p.parse_args(argv[1:]), call=call, post=post)
    if argv and argv[0] == "eval":
        p = argparse.ArgumentParser(prog="icp_qualifier eval")
        p.add_argument("--icp", required=True)
        p.add_argument("--labeled", required=True, help="JSON list of {lead, label}")
        p.add_argument("--target", type=float, default=85.0)
        p.add_argument("--loose", action="store_true", help="borderline agrees with either side")
        return cmd_eval(p.parse_args(argv[1:]))
    if argv and argv[0] == "gate":
        p = argparse.ArgumentParser(prog="icp_qualifier gate")
        p.add_argument("--icp", required=True, help="gate config json (mode gate)")
        p.add_argument("--lead", required=True, help="contact json file")
        p.add_argument("--run-count", type=int, default=0, help="agent runs already used")
        return cmd_gate(p.parse_args(argv[1:]))
    if argv and argv[0] == "gate-run":
        p = argparse.ArgumentParser(prog="icp_qualifier gate-run")
        p.add_argument("--icp-name", required=True)
        p.add_argument("--icp-dir")
        p.add_argument("--days", type=int, default=7)
        p.add_argument("--limit", type=int, default=100)
        p.add_argument("--agent", action="store_true", help="call the model for unknowns (spends API tokens)")
        return cmd_gate_run(p.parse_args(argv[1:]), call=call)
    if argv and argv[0] == "list-icps":
        p = argparse.ArgumentParser(prog="icp_qualifier list-icps")
        p.add_argument("--icp-dir")
        names = list_icps(icp_dir(p.parse_args(argv[1:]).icp_dir))
        print("\n".join(names) or "No saved ICPs.")
        return 0
    p = argparse.ArgumentParser(prog="icp_qualifier")
    p.add_argument("--icp", required=True, help="client ICP json")
    p.add_argument("--lead", required=True, help="lead json file")
    p.add_argument("--write", action="store_true")
    a = p.parse_args(argv)
    if a.write:
        print("Use the run command to write to HubSpot.", file=sys.stderr)
        return 2
    return cmd_score(a)


if __name__ == "__main__":
    sys.exit(main())
