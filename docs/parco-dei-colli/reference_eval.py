#!/usr/bin/env python3
"""VaiVia ontology v0.2: reference evaluator for the gold cases.

Pure Python, no database. It implements the request semantics written in
vaivia-ontology-model.md (v0.2) over fixture.json, so expected route lists can
be checked before any Cypher exists. It is a test oracle for the design, not
production code: the Neo4j queries must later return the same lists.

Usage: python3 reference_eval.py fixture.json gold_cases.json
"""
import json
import sys
import unicodedata
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP

# Calibration parameters (all pending owner decisions; see the model doc).
P = {
    "max_untagged_share": 0.20,       # a surface limit cannot pass above this untagged share on a leg
    "overlap_theta": 0.60,            # two cards may share at most this share of either route
    "cards": 3,
    "parking_walk_max_m": 300,
    "parking_ok_access": {"yes", "permissive"},
    "venue_access_max_m": 50,
    "family_gradient_ceiling_pct": 15,
    "use_availability": True,         # the app feature flag for the open/closed label
}
SAC = {f"T{i}": i for i in range(1, 7)}
EPS = 1e-9


def rhu(x):
    """Round half up to an integer (minutes are stored as integers)."""
    return int(Decimal(repr(x)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def fold(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c)).strip()


def adult_hours(leg):
    h = leg["distance_m"] / 1000 / 4
    v = leg["ascent_m"] / 300 + leg["descent_m"] / 500
    return max(h, v) + min(h, v) / 2


def all3(statuses):
    """AND over three-valued statuses."""
    if any(s == "fail" for s in statuses):
        return "fail"
    if any(s == "unknown" for s in statuses):
        return "unknown"
    return "pass"


def any3(statuses):
    """OR over three-valued statuses."""
    if any(s == "pass" for s in statuses):
        return "pass"
    if any(s == "unknown" for s in statuses):
        return "unknown"
    return "fail"


def not3(status):
    return {"pass": "fail", "fail": "pass", "unknown": "unknown"}[status]


def ok(b):
    return "pass" if b else "fail"


# ---------------------------------------------------------------- catalogue

class Catalogue:
    def __init__(self, fx):
        self.release = fx["release"]
        self.pois = {p["id"]: p for p in fx["pois"]}
        self.starts = {s["id"]: s for s in fx["starts"]}
        self.labels = {l["id"]: l for l in fx["start_labels"]}
        self.access = {a["id"]: a for a in fx["poi_accesses"]}
        self.trails = {t["id"]: t for t in fx["trails"]}
        self.munis = {m["id"]: m for m in fx["municipalities"]}
        self.overlap = {frozenset((a, b)): s for a, b, s in fx["overlaps"]}
        self.routes = {}
        for r in fx["routes"]:
            self._derive(r)
            self.routes[r["id"]] = r
        self._validate()
        for r in self.routes.values():
            r["assessments"] = {c: assess(self, r, c) for c in CHARACTERS}

    def _derive(self, r):
        """Release-scoped derivation: times from frozen measures, itinerary positions."""
        offset = 0
        for seq, leg in enumerate(r["legs"], start=1):
            leg["seq"] = seq
            hours = adult_hours(leg)
            leg["est_min_adult"] = rhu(hours * 60)
            leg["est_min_child"] = rhu(hours * 60 * 1.5)
            leg["est_min_bike"] = None  # no bicycle time model yet
            leg["visits"] = [{"poi": p, "pos_m": pos, "itin_pos_m": offset + pos} for p, pos in leg["visits"]]
            leg["passes_near"] = [{"poi": p, "pos_m": pos, "straight_m": d, "detour_network_m": None}
                                  for p, pos, d in leg["passes_near"]]
            offset += leg["distance_m"]
        r["distance_m"] = sum(l["distance_m"] for l in r["legs"])
        r["ascent_m"] = sum(l["ascent_m"] for l in r["legs"])

    def _validate(self):
        errors = []
        for r in self.routes.values():
            if r["start"] not in self.starts:
                errors.append(f"{r['id']}: unknown start")
            for l in r["legs"]:
                if sum(l["surface"].values()) != l["distance_m"]:
                    errors.append(f"{r['id']}:{l['role']}: surface metres != distance")
                for v in l["visits"]:
                    if not 0 <= v["pos_m"] <= l["distance_m"]:
                        errors.append(f"{r['id']}: visit outside leg")
                    if v["poi"] not in self.pois:
                        errors.append(f"{r['id']}: unknown POI {v['poi']}")
            if r["shape"] == "outbound_return" and [l["role"] for l in r["legs"]] != ["outbound", "return"]:
                errors.append(f"{r['id']}: outbound_return needs outbound then return legs")
        if errors:
            raise SystemExit("Fixture invariant errors:\n  " + "\n  ".join(errors))


def leg_of(r, role):
    return next((l for l in r["legs"] if l["role"] == role), None)


def time_of(r, pace, scope):
    """The single time source for filtering, cards and explanations."""
    if scope == "whole":
        vals = [l[f"est_min_{pace}"] for l in r["legs"]]
        return None if any(v is None for v in vals) else sum(vals)
    l = leg_of(r, scope)
    return None if l is None else l[f"est_min_{pace}"]


def scope_legs(r, scope):
    if scope in ("every_leg", "any_leg", "whole"):
        return r["legs"]
    l = leg_of(r, scope)
    return [l] if l else []


# ---------------------------------------------------------------- characters

def rule(rid, kind, status, measured=None, limit=None):
    return {"rule": rid, "kind": kind, "status": status, "measured": measured, "limit": limit}


def band(rid, value, lo, hi):
    if value is None:
        return rule(rid, "shape", "unknown", None, [lo, hi])
    return rule(rid, "shape", ok(lo <= value <= hi), value, [lo, hi])


def sac_rule(rid, r, max_grade):
    worst, unknown = 0, 0
    for l in r["legs"]:
        unknown += l.get("sac_unknown_m", 0)
        if l.get("sac_max"):
            worst = max(worst, SAC[l["sac_max"]])
    if worst > SAC[max_grade]:
        status = "fail"
    elif unknown > 0 or worst == 0:
        status = "unknown"
    else:
        status = "pass"
    return rule(rid, "envelope", status, f"T{worst}" if worst else None, max_grade)


def surface_eval(legs, kind, limit, aggregate=False):
    """Three-valued surface check. Untagged metres never count as asphalt or
    paving (D3), but a leg with too much untagged surface cannot pass."""
    if not legs:
        return "fail", None
    if aggregate:
        merged = Counter()
        for l in legs:
            merged.update(l["surface"])
        legs = [{"surface": merged, "distance_m": sum(l["distance_m"] for l in legs)}]
    statuses, worst = [], 0.0
    for l in legs:
        s, d = l["surface"], l["distance_m"]
        bad = s.get("asphalt", 0) + s.get("paved_generic", 0)
        if kind == "paved":
            bad += s.get("paved_other", 0)
        share, untagged = bad / d, s.get("untagged", 0) / d
        worst = max(worst, share)
        if share > limit + EPS:
            statuses.append("fail")
        elif untagged > P["max_untagged_share"] + EPS:
            statuses.append("unknown")
        else:
            statuses.append("pass")
    return all3(statuses), round(worst, 3)


def peak_visited(cat, r, poi_id):
    return any(v["poi"] == poi_id for l in r["legs"] for v in l["visits"])


def assess_family(cat, r):
    exp = [l.get("exposure") for l in r["legs"]]
    grads = [l.get("max_gradient_pct") for l in r["legs"]]
    return [
        band("family_1h.time_band", time_of(r, "child", "whole"), 45, 75),
        rule("family_1h.shape", "shape", ok(r["shape"] in ("loop", "out_and_back")), r["shape"]),
        rule("family_1h.max_distance", "shape", ok(r["distance_m"] <= 3000), r["distance_m"], 3000),
        rule("family_1h.max_ascent", "shape", ok(r["ascent_m"] <= 150), r["ascent_m"], 150),
        sac_rule("family_1h.max_sac", r, "T1"),
        rule("family_1h.no_exposure", "envelope",
             "fail" if "present" in exp else ("unknown" if None in exp or "unknown" in exp else "pass")),
        rule("family_1h.gradient_ceiling", "envelope",
             "unknown" if None in grads else ok(max(grads) <= P["family_gradient_ceiling_pct"]), max(g or 0 for g in grads)),
    ]


def assess_summit(cat, r):
    target = r.get("targets")
    reaches = bool(target) and "Peak" in cat.pois[target]["labels"] and peak_visited(cat, r, target)
    return [
        band("summit_2h.time_band", time_of(r, "adult", "whole"), 105, 135),
        rule("summit_2h.reaches_peak", "shape", ok(reaches), target),
        sac_rule("summit_2h.max_sac", r, "T2"),
    ]


def assess_bike(cat, r):
    def legal(l):
        if "bike_not_legal_m" not in l:
            return "unknown"
        if l["bike_not_legal_m"] > 0:
            return "fail"
        return "unknown" if l.get("bike_access_unknown_m", 0) > 0 else "pass"

    def mtb(l):
        if "mtb_max" not in l:
            return "unknown"
        if l["mtb_max"] > 1:
            return "fail"
        return "unknown" if l.get("mtb_unknown_m", 0) > 0 else "pass"

    return [
        band("bike_1h.time_band", time_of(r, "bike", "whole"), 50, 70),
        rule("bike_1h.loop", "shape", ok(r["shape"] == "loop"), r["shape"]),
        rule("bike_1h.legal", "envelope", all3([legal(l) for l in r["legs"]])),
        rule("bike_1h.max_mtb", "envelope", all3([mtb(l) for l in r["legs"]])),
    ]


def assess_restaurant(cat, r):
    out, ret = leg_of(r, "outbound"), leg_of(r, "return")
    rules = [rule("nature_to_restaurant.itinerary", "shape", ok(out is not None and ret is not None), r["shape"])]
    if out is None:
        rules.append(rule("nature_to_restaurant.venue_access", "envelope", "fail"))
        return rules
    rules.append(band("nature_to_restaurant.time_band", out["est_min_adult"], 30, 60))
    st, share = surface_eval([out], "asphalt", 0.20)
    rules.append(rule("nature_to_restaurant.max_possible_asphalt", "shape", st, share, 0.20))
    end = out.get("ends_at", {})
    acc = cat.access.get(end.get("access"))
    good = (acc is not None and acc["verified"] and acc["poi"] == r.get("targets")
            and "FoodVenue" in cat.pois[acc["poi"]]["labels"]
            and end.get("network_to_target_m", 1e9) <= P["venue_access_max_m"])
    rules.append(rule("nature_to_restaurant.venue_access", "envelope", ok(good), end.get("network_to_target_m"), 50))
    return rules


CHARACTERS = {
    "family_1h": {"fn": assess_family, "pace": "child", "scope": "whole", "band": (45, 75)},
    "bike_1h": {"fn": assess_bike, "pace": "bike", "scope": "whole", "band": (50, 70)},
    "summit_2h": {"fn": assess_summit, "pace": "adult", "scope": "whole", "band": (105, 135)},
    "nature_to_restaurant": {"fn": assess_restaurant, "pace": "adult", "scope": "outbound", "band": (30, 60)},
}


def assess(cat, r, character):
    rules = CHARACTERS[character]["fn"](cat, r)
    return {"result": all3([x["status"] for x in rules]),
            "envelope_pass": all(x["status"] == "pass" for x in rules if x["kind"] == "envelope"),
            "rules": rules}


# ---------------------------------------------------------------- conditions

def first_pos(r, poi_type, cat):
    pos = [v["itin_pos_m"] for l in r["legs"] for v in l["visits"] if poi_type in cat.pois[v["poi"]]["labels"]]
    return min(pos) if pos else None


def parking_status(cat, start):
    statuses = []
    for n in start.get("near", []):
        poi = cat.pois[n["poi"]]
        if "Parking" not in poi["labels"]:
            continue
        access, walk = poi.get("access"), n.get("walk_network_m")
        if access is not None and access not in P["parking_ok_access"]:
            statuses.append("fail")
        elif walk is not None and n.get("walk_path_verified") and walk > P["parking_walk_max_m"]:
            statuses.append("fail")
        elif access is None or walk is None or not n.get("walk_path_verified"):
            statuses.append("unknown")
        else:
            statuses.append("pass")
    return any3(statuses) if statuses else "fail"


def eval_cond(cat, r, c):
    if "all" in c:
        return all3([eval_cond(cat, r, x) for x in c["all"]])
    if "any" in c:
        return any3([eval_cond(cat, r, x) for x in c["any"]])
    if "not" in c:
        return not3(eval_cond(cat, r, c["not"]))
    a = c["attribute"]
    if a == "est_min":
        v = time_of(r, c["pace"], c["scope"])
        if v is None:
            return "unknown"
        if c["op"] == "between":
            lo, hi = c["value"]
            return ok(lo <= v <= hi)
        return ok(v <= c["value"])
    if a == "distance_m":
        return ok(r["distance_m"] <= c["value"])
    if a in ("possible_asphalt_share", "paved_share"):
        kind = "asphalt" if a == "possible_asphalt_share" else "paved"
        return surface_eval(scope_legs(r, c["scope"]), kind, c["value"], aggregate=c["scope"] == "whole")[0]
    if a == "visits_type":
        return ok(any(c["poi_type"] in cat.pois[v["poi"]]["labels"]
                      for l in scope_legs(r, c.get("scope", "any_leg")) for v in l["visits"]))
    if a == "visits_poi":
        return ok(any(v["poi"] == c["poi_id"] for l in scope_legs(r, c.get("scope", "any_leg")) for v in l["visits"]))
    if a == "visits_order":
        a_pos, b_pos = first_pos(r, c["first"], cat), first_pos(r, c["then"], cat)
        return ok(a_pos is not None and b_pos is not None and a_pos < b_pos)
    if a == "uses_trail":
        return ok(any(cat.trails[u["trail"]]["ref"] == c["value"] and u["shared_m"] >= cat.release["min_shared_trail_m"]
                      for u in r["uses_trail"]))
    if a == "start_parking":
        return parking_status(cat, cat.starts[r["start"]])
    raise ValueError(f"unknown attribute {a}")


# ---------------------------------------------------------------- find

def eligible_base(cat, r, label):
    """The shared mandatory filter (RECOMMEND profile). Every find, refine and
    near-miss goes through it; facts use only the revoked check."""
    if r["revoked"]:
        return False
    if P["use_availability"] and r["availability"] != "open":
        return False
    s = cat.starts[r["start"]]
    if s["review_status"] != "approved":
        return False
    return label is None or label in s["serves"]


def effective_window(spec):
    ch = CHARACTERS[spec["character_id"]]
    lo, hi = ch["band"]
    for c in spec.get("conditions", []):
        if c.get("attribute") == "est_min" and c["pace"] == ch["pace"] and c["scope"] == ch["scope"]:
            if c["op"] == "between":
                lo, hi = max(lo, c["value"][0]), min(hi, c["value"][1])
            else:
                hi = min(hi, c["value"])
    return lo, hi


def rank(cat, spec, routes):
    ch = CHARACTERS[spec["character_id"]]
    if spec.get("preference") == "easiest":
        def key(r):
            worst = max(SAC.get(l.get("sac_max"), 9) for l in r["legs"])
            return (worst, r["ascent_m"], max(l["max_gradient_pct"] for l in r["legs"]),
                    time_of(r, ch["pace"], ch["scope"]), r["id"])
    else:
        lo, hi = effective_window(spec)
        centre = (lo + hi) / 2

        def key(r):
            return (abs(time_of(r, ch["pace"], ch["scope"]) - centre), r["id"])
    return sorted(routes, key=key)


def pick_cards(cat, ranked):
    cards = []
    for r in ranked:
        if all(cat.overlap.get(frozenset((r["id"], c["id"])), 0) <= P["overlap_theta"] for c in cards):
            cards.append(r)
        if len(cards) == P["cards"]:
            break
    return [r["id"] for r in cards]


def find(cat, spec):
    label = spec.get("start_label")
    if label is not None:
        if label not in cat.labels:
            return {"outcome": "unknown_start"}
        if not any(s["review_status"] == "approved" and label in s["serves"] for s in cat.starts.values()):
            pending = sorted(s["id"] for s in cat.starts.values()
                             if s["review_status"] == "pending" and label in s.get("requested_for", []))
            return {"outcome": "start_awaiting_review", "pending_starts": pending}

    character = spec["character_id"]
    strict, near, reasons = [], [], Counter()
    excluded = set(spec.get("exclude_route_ids", []))
    for r in sorted(cat.routes.values(), key=lambda x: x["id"]):
        if r["id"] in excluded or not eligible_base(cat, r, label):
            continue
        a = r["assessments"][character]
        if not a["envelope_pass"]:
            reasons["envelope"] += 1
            continue
        diffs = []
        for x in a["rules"]:
            if x["status"] != "pass":
                diffs.append({"id": x["rule"], "status": x["status"],
                              "relaxable": x["kind"] == "shape" and x["status"] == "fail"})
        for c in spec.get("conditions", []):
            st = eval_cond(cat, r, c)
            if st != "pass":
                diffs.append({"id": c["id"], "status": st, "relaxable": c.get("relaxable", True)})
        if not diffs:
            strict.append(r)
        elif len(diffs) == 1 and diffs[0]["relaxable"]:
            near.append((r, diffs[0]))
        else:
            for d in diffs:
                if not d["relaxable"]:
                    reasons[f"character_{d['status']}:{d['id']}" if "." in d["id"] else f"user_{d['status']}:{d['id']}"] += 1

    ranked = rank(cat, spec, strict)
    out = {"strict": [r["id"] for r in ranked], "cards": pick_cards(cat, ranked),
           "near_misses": sorted(r["id"] for r, _ in near) if len(strict) < P["cards"] else [],
           "near_miss_differences": {r["id"]: d for r, d in near} if len(strict) < P["cards"] else {},
           "reasons": dict(reasons)}
    if len(strict) >= P["cards"]:
        out["outcome"] = "ok"
    elif strict:
        out["outcome"] = "few"
    elif near:
        out["outcome"] = "relaxed"
    else:
        out["outcome"] = "no_match"
    if spec.get("group_by") == "visited_peaks":
        groups = {}
        for r in ranked:
            for l in r["legs"]:
                for v in l["visits"]:
                    if "Peak" in cat.pois[v["poi"]]["labels"]:
                        groups.setdefault(v["poi"], [])
                        if r["id"] not in groups[v["poi"]]:
                            groups[v["poi"]].append(r["id"])
        out["groups"] = groups
    return out


# ---------------------------------------------------------------- facts

def fact(cat, op, p):
    if op == "leg_end_vs_venue":
        r = cat.routes[p["route"]]
        out = leg_of(r, "outbound")
        end = out.get("ends_at", {}) if out else {}
        acc = cat.access.get(end.get("access"))
        if acc and acc["poi"] == p["venue"]:
            return {"ends_at_venue": True, "network_to_entrance_m": end["network_to_target_m"]}
        near = [n for l in r["legs"] for n in l["passes_near"] if n["poi"] == p["venue"]]
        res = {"ends_at_venue": False}
        if near:
            n = min(near, key=lambda x: x["straight_m"])
            res["passes_near_straight_m"] = n["straight_m"]
            res["reachability"] = "unknown" if n["detour_network_m"] is None else "network detour computed"
        return res
    if op == "venue_hours":
        v = cat.pois[p["venue"]]
        if not v.get("opening_hours_text"):
            return {"answer": "Opening hours unknown — check before you go"}
        return {"answer": f"Mapped hours ({v['opening_hours_source']}, {v['opening_hours_source_date']}): "
                          f"{v['opening_hours_text']}. Not a guarantee — check before you go"}
    if op == "poi_routes":
        visiting, closed, near = [], [], []
        for r in sorted(cat.routes.values(), key=lambda x: x["id"]):
            if r["revoked"]:
                continue
            if any(v["poi"] == p["poi"] for l in r["legs"] for v in l["visits"]):
                visiting.append(r["id"])
                if r["availability"] != "open":
                    closed.append(r["id"])
            elif any(n["poi"] == p["poi"] for l in r["legs"] for n in l["passes_near"]):
                near.append(r["id"])
        return {"visiting": visiting, "closed": closed, "passing_near": near}
    if op == "starts_near_transit":
        res = []
        for s in sorted(cat.starts.values(), key=lambda x: x["id"]):
            if s["review_status"] != "approved":
                continue
            for n in s.get("near", []):
                if "TransitStop" in cat.pois[n["poi"]]["labels"]:
                    res.append({"start": s["id"], "stop": n["poi"], "straight_m": n["straight_m"],
                                "walk_network_m": n["walk_network_m"]})
        return {"starts": res, "claim": "mapped stop only; no service or timetable"}
    if op == "route_characters":
        r = cat.routes[p["route"]]
        res = {"created_for": r["created_for"],
               "passes": sorted(c for c, a in r["assessments"].items() if a["result"] == "pass")}
        for c, a in r["assessments"].items():
            res[f"{c}_failing_rules"] = sorted(x["rule"] for x in a["rules"] if x["status"] == "fail")
        return res
    raise ValueError(op)


def resolve(cat, q):
    fq, hits = fold(q), []
    for kind, coll in (("start_label", cat.labels), ("municipality", cat.munis),
                       ("trail", cat.trails), ("poi", cat.pois)):
        for e in coll.values():
            if fq in [fold(n) for n in e.get("search_names", "").split("|") if n]:
                hits.append(f"{kind}:{e['id']}")
    return sorted(hits)


# ---------------------------------------------------------------- runner

def compare(expected, actual):
    """Return a list of mismatches. strict/near_misses/visiting compare as sets."""
    problems = []
    unordered = {"strict", "near_misses", "visiting", "closed", "passing_near", "pending_starts"}
    for k, ev in expected.items():
        av = actual.get(k)
        if k == "reason":
            if not any(ev in key for key in actual.get("reasons", {})):
                problems.append(f"reason {ev!r} not in {actual.get('reasons')}")
        elif k == "groups" and isinstance(ev, list):
            for i, (eg, ag) in enumerate(zip(ev, av)):
                problems += [f"group {i}: {p}" for p in compare(eg, ag)]
        elif k in unordered:
            if sorted(ev) != sorted(av or []):
                problems.append(f"{k}: expected {sorted(ev)}, got {sorted(av or [])}")
        elif ev != av:
            problems.append(f"{k}: expected {ev}, got {av}")
    return problems


def run(cat, case):
    t = case["type"]
    if t == "find":
        return find(cat, case["spec"])
    if t == "alternatives":
        return {"groups": [find(cat, s) for s in case["specs"]]}
    if t == "fact":
        return fact(cat, case["operation"], case["params"])
    if t == "unsupported":
        return {"outcome": "unsupported"}
    if t == "resolve":
        return {q: resolve(cat, q) for q in case["queries"]}
    raise ValueError(t)


def main(fixture_path, gold_path):
    cat = Catalogue(json.load(open(fixture_path, encoding="utf-8")))
    cases = json.load(open(gold_path, encoding="utf-8"))["cases"]
    failures = 0
    for case in cases:
        actual = run(cat, case)
        expected = case.get("expect", case.get("queries"))
        problems = compare(expected, actual)
        status = "PASS" if not problems else "FAIL"
        failures += bool(problems)
        print(f"{status} {case['id']:5} {', '.join(case.get('covers', []))}")
        for p in problems:
            print(f"        {p}")
    print(f"\n{len(cases) - failures}/{len(cases)} gold cases pass")
    return failures


if __name__ == "__main__":
    sys.exit(1 if main(*sys.argv[1:3]) else 0)
