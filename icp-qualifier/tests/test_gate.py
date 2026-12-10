import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from icp_qualifier import gate, __main__ as cli  # noqa: E402
from icp_qualifier.model import gate_agent  # noqa: E402

CFG_PATH = os.path.join(ROOT, "context", "icp.higher-ed.example.json")
with open(CFG_PATH) as f:
    CFG = json.load(f)

FIT = {"email": "dean@state.edu", "entity_type": "Higher Ed", "institution_type": "4-year public",
       "revenue": "410000000", "country": "United States", "company_matched": True}


def lead(**kw):
    return dict(FIT, **kw)


class Rules(unittest.TestCase):
    def test_all_pass(self):
        r = gate.check(FIT, CFG)
        self.assertEqual(r["result"], "pass")
        self.assertEqual(r["confidence"], "high")

    def test_any_fail_is_fail(self):
        r = gate.check(lead(revenue="12000000", entity_type=""), CFG)
        self.assertEqual(r["result"], "fail")
        self.assertEqual(r["reasons"], ["Revenue $12,000,000 under $25,000,000"])

    def test_for_profit_fails(self):
        self.assertEqual(gate.check(lead(institution_type="4-year for-profit"), CFG)["result"], "fail")

    def test_community_college_fails(self):
        self.assertEqual(gate.check(lead(institution_type="Community College"), CFG)["result"], "fail")

    def test_free_and_disposable_mail_fail(self):
        self.assertIn("Free mail: gmail.com", gate.check(lead(email="a@gmail.com"), CFG)["reasons"])
        self.assertEqual(gate.check(lead(email="a@mailinator.com"), CFG)["result"], "fail")

    def test_role_address_without_company_is_unknown(self):
        r = gate.check(lead(email="info@state.edu", company_matched=False), CFG)
        self.assertEqual(r["result"], "unknown")
        self.assertEqual(gate.check(lead(email="info@state.edu"), CFG)["result"], "pass")

    def test_blank_is_unknown_not_fail(self):
        r = gate.check(lead(revenue="", entity_type=""), CFG)
        self.assertEqual(r["result"], "unknown")
        self.assertEqual(r["confidence"], "low")
        self.assertIn("No revenue figure", r["reasons"])

    def test_outside_us_fails(self):
        self.assertEqual(gate.check(lead(country="Canada"), CFG)["result"], "fail")

    def test_student_entity_fails(self):
        self.assertEqual(gate.check(lead(entity_type="student"), CFG)["result"], "fail")

    def test_company_flag_is_copied(self):
        r = gate.step1({"company_icp_result": "Pass"}, CFG)
        self.assertEqual((r["result"], r["reasons"]), ("pass", ["Copied from company ICP flag"]))


class Entry(unittest.TestCase):
    def base(self, **kw):
        return dict({"createdate": "2027-02-01T10:00:00Z", "icp_fit_result": "", "is_customer": False,
                     "open_deal": False}, **kw)

    def test_new_contact_enters(self):
        self.assertEqual(gate.eligible(self.base(), "2027-01-04"), (True, ""))

    def test_before_go_live_skipped(self):
        self.assertFalse(gate.eligible(self.base(createdate="2026-12-01"), "2027-01-04")[0])

    def test_ms_timestamp(self):
        self.assertTrue(gate.eligible(self.base(createdate="1801000000000"), "2027-01-04")[0])

    def test_already_checked_customer_deal_skipped(self):
        self.assertEqual(gate.eligible(self.base(icp_fit_result="fail"), None)[1], "already checked")
        self.assertEqual(gate.eligible(self.base(is_customer=True), None)[1], "customer contact")
        self.assertEqual(gate.eligible(self.base(open_deal=True), None)[1], "on an open deal")


class Pipeline(unittest.TestCase):
    def counting_agent(self, results):
        calls = []

        def agent(l, cfg, prior):
            calls.append(l)
            r = results[len(calls) - 1]
            return {"result": r, "reasons": ["agent " + r], "source": "agent", "confidence": "medium", "rules": {}}
        return agent, calls

    def test_rules_decide_no_agent(self):
        agent, calls = self.counting_agent([])
        r = gate.run(FIT, CFG, agent=agent)
        self.assertEqual((r["result"], r["next"], r["run_count"], calls), ("pass", "marketing", 0, []))

    def test_fail_goes_non_marketing(self):
        r = gate.run(lead(email="a@gmail.com"), CFG)
        self.assertEqual(r["next"], "non_marketing")

    def test_unknown_agent_decides(self):
        agent, calls = self.counting_agent(["pass"])
        r = gate.run(lead(revenue=""), CFG, agent=agent)
        self.assertEqual((r["result"], r["source"], r["run_count"]), ("pass", "agent", 1))

    def test_unknown_enrich_then_second_run_then_review(self):
        agent, calls = self.counting_agent(["unknown", "unknown", "pass"])
        enriched = []
        r = gate.run(lead(revenue=""), CFG, agent=agent, enrich=lambda l: enriched.append(1) or l)
        self.assertEqual(len(calls), 2)
        self.assertEqual(enriched, [1])
        self.assertEqual((r["next"], r["run_count"]), ("review_queue", 2))

    def test_enrichment_can_resolve(self):
        agent, calls = self.counting_agent(["unknown"])
        r = gate.run(lead(revenue=""), CFG, agent=agent, enrich=lambda l: dict(l, revenue="90000000"))
        self.assertEqual((r["result"], r["source"], len(calls)), ("pass", "enrichment", 1))

    def test_run_count_cap_holds_across_calls(self):
        agent, calls = self.counting_agent(["pass"])
        r = gate.run(lead(revenue=""), CFG, agent=agent, run_count=2)
        self.assertEqual((calls, r["next"]), ([], "review_queue"))

    def test_no_agent_goes_to_review(self):
        r = gate.run(lead(revenue=""), CFG)
        self.assertEqual((r["result"], r["next"], r["run_count"]), ("unknown", "review_queue", 0))

    def test_props(self):
        p = gate.props(dict(gate.run(FIT, CFG)), today="2027-02-01")
        self.assertEqual(p["icp_fit_result"], "pass")
        self.assertEqual(p["icp_fit_source"], "rules")
        self.assertEqual(p["icp_checked_date"], "2027-02-01")
        self.assertEqual(p["icp_run_count"], "0")
        self.assertEqual(set(p), {"icp_fit_result", "icp_fit_reason", "icp_fit_source",
                                  "icp_checked_date", "icp_run_count", "icp_confidence"})


class Agent(unittest.TestCase):
    def setUp(self):
        os.environ["ANTHROPIC_API_KEY"] = "test"
        self.prior = gate.check(lead(revenue=""), CFG)

    def tearDown(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)

    def call(self, text):
        sent = []
        agent = gate_agent("sys", post=lambda payload, key: sent.append(payload) or {"content": [{"text": text}]})
        return agent(lead(revenue=""), CFG, self.prior), sent

    def test_agent_pass(self):
        r, sent = self.call('{"result": "pass", "reason": "IPEDS revenue $300M", "confidence": "high"}')
        self.assertEqual((r["result"], r["source"], r["confidence"]), ("pass", "agent", "high"))
        body = json.loads(sent[0]["messages"][0]["content"])
        self.assertEqual(set(body), {"rules", "contact", "rule_check"})

    def test_fail_without_reason_becomes_unknown(self):
        r, _ = self.call('{"result": "fail", "reason": ""}')
        self.assertEqual(r["result"], "unknown")

    def test_bad_output_keeps_rule_result(self):
        r, _ = self.call("not json")
        self.assertEqual((r["result"], r["confidence"]), ("unknown", "low"))

    def test_no_key_agent_off(self):
        os.environ.pop("ANTHROPIC_API_KEY")
        r, sent = self.call("{}")
        self.assertEqual(sent, [])
        self.assertEqual(r["result"], "unknown")


def fake_hubspot(log):
    contacts = [
        {"id": "1", "properties": {"email": "dean@state.edu", "createdate": "2027-02-01T00:00:00Z",
                                   "contact_entity_type": "Higher Ed", "country": "United States"}},
        {"id": "2", "properties": {"email": "x@gmail.com", "createdate": "2027-02-01T00:00:00Z"}},
        {"id": "3", "properties": {"email": "old@state.edu", "createdate": "2026-11-01T00:00:00Z"}},
        {"id": "4", "properties": {"email": "cfo@tiny.edu", "createdate": "2027-02-01T00:00:00Z",
                                   "contact_entity_type": "Higher Ed", "icp_fit_result": "pass"}},
    ]

    def call(method, path, body=None):
        log.append((method, path, body))
        if path.endswith("/contacts/search"):
            return {"results": contacts}
        if "associations" in path:
            return {"results": [{"from": {"id": "1"}, "to": [{"toObjectId": 9}]}]}
        if "companies/batch/read" in path:
            return {"results": [{"id": "9", "properties": {"institution_type": "4-year public",
                                                           "annualrevenue": "300000000"}}]}
        raise AssertionError(method + " " + path)
    return call


class GateRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        with open(os.path.join(self.tmp, "he.json"), "w") as f:
            json.dump(CFG, f)
        os.environ.pop("ANTHROPIC_API_KEY", None)

    def test_report_only(self):
        log = []
        self.assertEqual(cli.main(["gate-run", "--icp-name", "he", "--icp-dir", self.tmp], call=fake_hubspot(log)), 0)
        self.assertTrue(all(m == "POST" for m, _, _ in log))
        read = [b for _, p, b in log if p.startswith("/crm/v3/objects/companies")][0]
        self.assertIn("annualrevenue", read["properties"])
        self.assertIn("institution_type", read["properties"])


class Cli(unittest.TestCase):
    def test_gate_command_subprocess(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(FIT, f)
        env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
        env.pop("ANTHROPIC_API_KEY", None)
        out = subprocess.run([sys.executable, "-m", "icp_qualifier", "gate", "--icp", CFG_PATH, "--lead", f.name],
                             capture_output=True, text=True, env=env, cwd=ROOT)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["props"]["icp_fit_result"], "pass")


if __name__ == "__main__":
    unittest.main()
