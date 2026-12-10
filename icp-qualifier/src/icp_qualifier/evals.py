"""Agreement with human labels. Lifecycle step 4: test outputs before launch.

Labeled file: JSON list of {"lead": {...}, "label": "good_fit|borderline|bad_fit"}.
Borderline counts as agreeing with either neighbour only when strict is off.
"""
from .scorer import score_lead

VERDICTS = ("good_fit", "borderline", "bad_fit")


def agreement(cases, icp, refine=None, strict=True):
    confusion = {h: {m: 0 for m in VERDICTS} for h in VERDICTS}
    misses = []
    for i, case in enumerate(cases):
        human = case["label"]
        res = score_lead(case["lead"], icp)
        if refine:
            res = refine(case["lead"], res)
        got = res["verdict"]
        confusion[human][got] += 1
        ok = got == human or (not strict and "borderline" in (got, human))
        if not ok:
            misses.append({"case": i, "label": human, "got": got, "reasons": res["reasons"]})
    n = len(cases) or 1
    return {"cases": len(cases), "agreement": round(100.0 * (len(cases) - len(misses)) / n, 1),
            "confusion": confusion, "misses": misses}
