import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REPO = os.path.dirname(ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

from icp_qualifier import evals, hubspot, score_lead, __main__ as cli  # noqa: E402

with open(os.path.join(ROOT, "context", "icp.example.json")) as f:
    ICP = json.load(f)
ICP_X = json.loads(json.dumps(ICP))
ICP_X["disqualifiers"]["domains"] = ["hubspot.com"]

CASES = [
    {"email": "rep@hubspot.com", "jobtitle": "VP", "industry": "Software", "country": "Canada", "numberofemployees": "50"},
    {"email": "a@x.com"},
    {"email": "a@x.com", "industry": "Software", "country": "Canada", "jobtitle": "CEO"},
    {"email": "a@x.com", "industry": "Mining", "country": "France", "jobtitle": "Clerk", "numberofemployees": "3"},
    {"email": "a@x.com", "industry": "Construction", "country": "United States", "jobtitle": "Estimator", "numberofemployees": "8"},
    {"email": "a@x.com", "industry": "Software", "numberofemployees": "1000+"},
]


class MissingData(unittest.TestCase):
    def test_blank_record_is_borderline_not_bad(self):
        r = score_lead({"email": "a@x.com"}, ICP)
        self.assertEqual(r["verdict"], "borderline")
        self.assertEqual(r["reasons"][0], "Not enough data to judge")

    def test_known_fields_only(self):
        r = score_lead(CASES[2], ICP)
        self.assertEqual((r["verdict"], r["score"]), ("good_fit", 100))

    def test_known_misses_still_bad(self):
        self.assertEqual(score_lead(CASES[3], ICP)["verdict"], "bad_fit")

    def test_excluded_domain(self):
        r = score_lead(CASES[0], ICP_X)
        self.assertEqual(r["reasons"], ["Excluded domain: hubspot.com"])


@unittest.skipUnless(shutil.which("node"), "node not installed")
class JsParity(unittest.TestCase):
    def test_site_matches_python(self):
        js = ("const I=require(%s);const icp=%s;const cases=%s;"
              "console.log(JSON.stringify(cases.map(c=>I.scoreLead(c,icp))))") % (
            json.dumps(os.path.join(REPO, "docs", "scorer.js")), json.dumps(ICP_X), json.dumps(CASES))
        out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
        for case, got in zip(CASES, out):
            want = score_lead(case, ICP_X)
            self.assertEqual((got["verdict"], got["score"], got["reasons"]),
                             (want["verdict"], want["score"], want["reasons"]), case)


class Customers(unittest.TestCase):
    def test_contact_or_company_customer(self):
        self.assertTrue(hubspot.is_customer({"properties": {"lifecyclestage": "customer"}}))
        self.assertTrue(hubspot.is_customer({"properties": {}}, {"lifecyclestage": "customer"}))
        self.assertFalse(hubspot.is_customer({"properties": {"lifecyclestage": "lead"}}, {}))



class RunSkipsCustomers(unittest.TestCase):
    def test_run(self):
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, "l.json"), "w") as f:
            json.dump(ICP, f)
        contacts = [
            {"id": "1", "properties": {"email": "x@gmail.com", "jobtitle": "Student"}},
            {"id": "2", "properties": {"email": "c@client.com", "lifecyclestage": "customer"}},
        ]
        seen = []

        def call(method, path, body=None):
            seen.append(path)
            if path.endswith("/contacts/search"):
                return {"results": contacts}
            if "associations" in path:
                return {"results": []}
            raise AssertionError(path)

        os.environ.pop("ANTHROPIC_API_KEY", None)
        import io, contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["run", "--icp-name", "l", "--icp-dir", tmp], call=call), 0)
        self.assertIn("x@gmail.com", out.getvalue())
        self.assertNotIn("client.com", out.getvalue())
        self.assertIn("customers skipped 1", out.getvalue())
        self.assertFalse(any("hooks" in p for p in seen))


class Eval(unittest.TestCase):
    def labeled(self):
        return [{"lead": CASES[2], "label": "good_fit"}, {"lead": CASES[3], "label": "bad_fit"},
                {"lead": CASES[4], "label": "good_fit"}]

    def test_agreement(self):
        rep = evals.agreement(self.labeled(), ICP)
        self.assertEqual((rep["cases"], rep["agreement"]), (3, 66.7))
        self.assertEqual(rep["misses"][0]["got"], "borderline")
        self.assertEqual(evals.agreement(self.labeled(), ICP, strict=False)["agreement"], 100.0)

    def test_eval_command_exit_code(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(self.labeled(), f)
        env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
        icp = os.path.join(ROOT, "context", "icp.example.json")
        base = [sys.executable, "-m", "icp_qualifier", "eval", "--icp", icp, "--labeled", f.name]
        self.assertEqual(subprocess.run(base, capture_output=True, env=env, cwd=ROOT).returncode, 1)
        self.assertEqual(subprocess.run(base + ["--target", "60"], capture_output=True, env=env, cwd=ROOT).returncode, 0)


if __name__ == "__main__":
    unittest.main()
