# Agent 1: ICP Qualifier

Catch bad-fit leads the moment they hit the CRM, say why, tell the account owner,
so paid targeting gets fixed in days, not at month end.

Ask source: Chris Goodman, #ai-chatroom 2026-09-03. Accelo task 12396.

## Run

```
python3 -m icp_qualifier --icp context/icp.example.json --lead tests/fixtures/bad_fit.json
```

Needs `src` on the path: `cd agents/icp-qualifier && PYTHONPATH=src python3 -m icp_qualifier ...`

Dry run by default. Prints verdict, score, reasons, and the Slack text.
`--write` pushes to HubSpot and needs `HUBSPOT_TOKEN`. Leave it off until the
property mapping in `context/icp.example.json` is approved.

## Two modes

- Score (default): 0 to 100 against a weighted ICP, verdict good_fit, borderline, bad_fit. Paid lead triage.
- Gate: pass, fail or unknown, checked once per new contact. Every rule must pass, any fail is fail, blanks stay unknown. Unknowns get at most two agent runs (before and after enrichment), then a person. Config `context/icp.higher-ed.example.json`, HubSpot build in `docs/hubspot/icp-gate-higher-ed.md`.

```
PYTHONPATH=src python3 -m icp_qualifier gate --icp context/icp.higher-ed.example.json --lead contact.json
PYTHONPATH=src python3 -m icp_qualifier gate-run --icp-name <saved config> --days 30
```

Gate writes nothing to HubSpot from the code. The workflow and Custom agent write the six ICP properties.

## How it scores

1. Hard disqualifiers (excluded industry, country, free email, excluded domain such as `hubspot.com`, student titles). Any hit is `bad_fit`.
2. Weighted criteria (industry, size, title seniority, geography). Score 0 to 100 on the fields that are filled. A blank field is not held against the lead. Under 60% of the weight known (`min_known`) means `borderline` with "Not enough data to judge", never `bad_fit`.
3. Gray band (default 40 to 69): optional model call with `prompts/system.md` for a reason. Off without `ANTHROPIC_API_KEY`.
4. Verdict: `good_fit`, `borderline`, `bad_fit`.

## HubSpot mapping (LAIRE live portal 533215, read only so far)

Existing properties found, reuse before creating: company `hs_ideal_customer_profile`,
`tal_tier`, `hs_is_target_account`; contact `not_a_fit_`, `quality_of_lead`.
Option values for `not_a_fit_` and `quality_of_lead` still need checking before `--write`.

## Per client setup

Copy `context/icp.example.json`, fill from the client ICP doc, run the evals in `tests/`.

## Run on LAIRE HubSpot contacts

```
export HUBSPOT_TOKEN=...            # LAIRE private app token or service key
cd icp-qualifier
PYTHONPATH=src python3 -m icp_qualifier list-icps
PYTHONPATH=src python3 -m icp_qualifier run --icp-name acme --days 7 --source PAID_SOCIAL
```

- Pulls contacts created in the last N days (portal 533215). `--source` filters Original Source, e.g. `PAID_SOCIAL`.
- Fills missing industry, size, country from the associated company.
- HubSpot stores contact size as a range ("5-25"). A range that overlaps the ICP range counts as a fit.
- Skips customer contacts and contacts at a customer company (lifecycle stage customer or evangelist).
- Report only by default. Prints verdict, score, reasons per contact.
- `--notify` posts one Slack digest of bad_fit and borderline leads, with record links, to the incoming webhook in `SLACK_WEBHOOK_URL` (or the variable named in the ICP's `slack.webhook_env`). No webhook, no post, and it says so.

Weekly routine: `run --icp-name laire --days 7 --notify`, add `--write` once the mapping is approved.

## Test before launch (eval)

```
PYTHONPATH=src python3 -m icp_qualifier eval --icp icps/laire.json --labeled labeled.json --target 85
```

`labeled.json` is a list of `{"lead": {...}, "label": "good_fit|borderline|bad_fit"}`, labeled by the account owner. Prints agreement, a confusion table and every miss. Exit 1 below target. Keep labeled files out of the repo.

## LAIRE ICP

`icps/laire.json`, copy in the Drive folder "LAIRE ICP Qualifier - Saved ICPs". Built from the 2026 MAP: industries
(manufacturing, construction, financial services, SaaS, B2B professional services) and personas (Molly, Owen, Fran).
Excludes `hubspot.com` and `lairedigital.com` and agency industries. The 10 to 1000 employee range is an assumption.

## Saved ICPs

Saved ICPs are JSON files in a folder (`./icps`, or `$ICP_DIR`, or `--icp-dir`). `icps/` is gitignored.
The shared copy lives in the Drive folder "LAIRE ICP Qualifier - Saved ICPs". Download a file into `icps/` and use its name.
The site's Download file and Load from file buttons use the same format.

## Writing back to HubSpot

`run --write` is blocked until `hubspot_mapping.json` has `"approved": true`.
Proposed mapping (needs sign-off): good_fit sets `not_a_fit_` Yes and `quality_of_lead` High;
borderline sets Medium; bad_fit sets No and Low, plus `why_disqualified_` Industry or Company Size when the reason says so.
Never overwrites a contact where `not_a_fit_` or `quality_of_lead` is already set.
