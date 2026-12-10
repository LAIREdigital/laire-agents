# HubSpot setup: ICP fit gate (higher ed)

Pass, fail or unknown, checked once when a contact enters HubSpot. Rules
decide what they can for free. Only contacts the rules leave unknown reach the
Custom agent. Code twin: `icp-qualifier/src/icp_qualifier/gate.py`, config
`icp-qualifier/context/icp.higher-ed.example.json`. Same rules in both, so a
dry run of the code predicts what the workflow will do.

HubSpot agents and workflows can't be created through the API from here.
Build in the UI. Everything below is paste ready.

## Prototype and build script

`build_gate_workflow.py` creates section 3 by API, switched off: one branch per
rule outcome, each setting result, source, confidence and reason, and a default
branch for the agent step. Create the properties first. Prototype built in the
LAIRE portal on 2026-12-10 with stand-in Contact Entity Type and Institution Type
properties in an "ICP Qualifier (prototype)" group.

Not in the script, add in the UI: the Custom agent action on the default
branch, ICP Checked Date (set to enrollment date), ICP Run Count, set marketing
contact on pass, enrichment and the second run, the review task. Created date
after go-live in enrollment.

## 1. Properties (contact)

| Internal name | Label | Type | Options |
| --- | --- | --- | --- |
| `icp_fit_result` | ICP Fit Result | Dropdown | pass, fail, unknown |
| `icp_fit_reason` | ICP Fit Reason | Multi-line text | |
| `icp_fit_source` | ICP Fit Source | Dropdown | rules, agent, enrichment, manual |
| `icp_checked_date` | ICP Checked Date | Date | |
| `icp_run_count` | ICP Run Count | Number | 0 to 2 |
| `icp_confidence` | ICP Confidence | Dropdown | high, medium, low |

Add `icp_fit_result` on the company too, so one checked contact covers the
rest of its institution. Reuse the portal's existing Entity Type and Persona
properties. Set the internal names in the config `hubspot` block if the
portal uses other names.

## 2. Credit guardrails (before anything turns on)

- Settings, AI, Credits: set a Custom Agents limit. Default cap 2,500 a month.
- Alerts at 50% and 80% of the cap.
- When the cap is hit, new contacts stay unknown and go to review.
- Test the agent in setup and read the action-unit estimate. Over 5 units a run: tighten step 1 or shorten the prompt. Don't raise the cap.

## 3. Workflow: ICP gate

Contact based. Enrollment, all true:

- Create date is after the go-live date.
- ICP Fit Result is unknown (empty).
- Lifecycle stage is not Customer.
- Number of associated deals is 0 (or no open deal).

Re-enrollment off. Covers every entry point (imports, manual, integrations, forms).

Step 1, rules (no credits):

1. Branch: associated company ICP Fit Result is pass or fail. Copy it to the contact, Source = rules. End.
2. Branch: email domain is free mail, disposable or known spam (list in the config). Set fail, Source = rules. End.
3. Branch: associated company has Entity Type and annual revenue filled.
   - Any of: Entity Type in Student, Vendor, Competitor, Personal; institution type for-profit or 2-year; revenue under 25,000,000; country not United States. Set fail. End.
   - All of: Entity Type Higher Ed; 4-year public or private nonprofit; revenue 25,000,000 or more; country United States. Set pass. End.
4. Anything else: go to step 2.

Step 2, agent: run the Custom agent (section 4). Increase ICP Run Count by 1.

Step 3, result:

- pass: set marketing contact, enroll in the vertical contact track.
- fail: leave non-marketing. Never becomes a lead.
- unknown and Run Count is 1: send to enrichment, wait, then run the agent once more.
- unknown and Run Count is 2: create a review task for the queue owner. No third run.

Always set ICP Checked Date to today. Imports: throttle with a delay or a
batch, so one bad import can't spend the month. Kill switch: turn this
workflow off and every run stops.

## 4. Custom agent

Name: ICP Fit Gate

Goal: Decide pass, fail or unknown for one contact against the ICP rules. Write
the result. Never change lifecycle stage, owner, or delete anything.

Knowledge: paste the `rules` block from the client config.

Instructions: paste `icp-qualifier/prompts/gate.md`.

Actions: read contact and associated company properties; update
`icp_fit_result`, `icp_fit_reason`, `icp_fit_source` (= agent),
`icp_confidence`.

## 5. Test plan

1. Build unpublished, cap set.
2. Label 50 records fit or not fit with sales. Run `gate` or `gate-run` on them first to see where rules land.
3. Run the agent on the same 50. Report agreement, units per run, unknown rate.
4. Fix rules and prompt, rerun on 50 new records.
5. Go live on new contacts. Review results, reasons and queue size weekly for 30 days.

Go-live bar: 90% agreement with the human label, no false fail on a known
customer, 5 units a run or less.

## Dry run from the code

```
export HUBSPOT_TOKEN=...
cd icp-qualifier
PYTHONPATH=src python3 -m icp_qualifier gate-run --icp-name <saved config> --days 30
```

Report only. Prints result, source, next step and reasons per contact.
`--agent` calls the model on unknowns (needs `ANTHROPIC_API_KEY`).
