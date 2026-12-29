"""Check the image index, prompt lengths, recorded judgments and task sensitivity."""
import argparse
from collections import defaultdict
from fractions import Fraction
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from pathlib import Path
from statistics import median
import csv

from measure_cards import assess, measure
from verify_rating_statistics import DOMAINS, read_records

ROOT = Path(__file__).resolve().parents[1]
CONDITIONS = ("basic_local_editing", "full_preservation_checklist", "relation_constrained_method")
TASKS = ("plant_soap", "cereal_biscuit", "city_postcard")


def verify_artwork(tables_only):
    with (ROOT / "artwork-index.csv").open(encoding="utf-8-sig", newline="") as stream:
        index = list(csv.DictReader(stream))
    if not tables_only:
        for entry in index:
            assert sha256((ROOT / entry["file"]).read_bytes()).hexdigest() == entry["sha256"]
        print("Verified original artwork files:", len(index))
        if (ROOT / "cases").is_dir():
            verify_cases()
    return {item["candidate"]: item for item in index if item["candidate"]}


def verify_cases():
    cases = read_records("../cases/case_index.csv")
    references = read_records("../cases/reference_index.csv")
    assert len(cases) == 38 and len(references) == 43
    files = {row["candidate_file"]: row["sha256"] for row in cases}
    for row in references:
        assert row["case_id"] in {case["case_id"] for case in cases}
        assert files.setdefault(row["reference_file"], row["sha256"]) == row["sha256"]
    assert len(files) == 62
    for filename, digest in files.items():
        assert sha256((ROOT / filename).read_bytes()).hexdigest() == digest
    print("Verified illustrative case files:", len(files))


def verify_cards(index, tables_only):
    decisions = {}
    for row in read_records("biscuit_card_measurements.csv"):
        candidate = row["candidate"]
        boundaries = tuple(Fraction(row[key]) for key in ("left_px", "right_px", "top_px", "bottom_px"))
        if candidate in index and not tables_only:
            assert measure(ROOT / index[candidate]["file"]) == boundaries
        decision = assess(boundaries)
        for field in ("center_pass", "size_pass"):
            assert str(decision[field]) == row[field]
        decisions[candidate] = decision
        from_image = candidate in index and not tables_only
        print(candidate, "image measurement" if from_image else "recorded boundaries", decision)
    return decisions


def check_counts(decisions):
    counts = defaultdict(lambda: [0, 0])
    for file in ("calibration_round1_checks", "calibration_round2_checks",
                 "prospective_round1_original_checks", "biscuit_round2_checks"):
        for row in read_records(file + ".csv"):
            name = row["candidate"]
            passed = row["final"] == "pass"
            if (name, row["clause"], row["subrequirement"]) == ("P45", "style", "2"):
                # Apply the exact-size reassessment without editing the initial record.
                decision = decisions["P45"]
                passed = passed and decision["size_pass"]
            counts[name][0] += passed
            counts[name][1] += 1
    for row in read_records("reassessed_totals.csv"):
        name = row["candidate"]
        if row["basis"] == "author_confirmed_aggregate":
            assert counts[name][0] == int(row["initial_passed"])
            counts[name][0] = int(row["reassessed_passed"])
        assert counts[name] == [int(row["reassessed_passed"]), int(row["total"])]
    for row in read_records("additional_round_check_summaries.csv"):
        counts[row["candidate"]] = [int(row["passed"]), int(row["total"])]
    return counts


def percent(ratio):
    value = Decimal(100 * ratio.numerator) / ratio.denominator
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def verify_sensitivity(index, decisions):
    prompts = read_records("submitted_prompts.csv")
    for row in prompts:
        assert len(row["prompt_original"]) == int(row["prompt_characters"])
        assert row["candidate"] in index
    first = {(row["task"], row["condition"]): row for row in prompts if row["candidate"].startswith("P")}
    endpoints = {(r["task"], r["condition"]): r for r in read_records("endpoint_rating_medians.csv")}
    counts = check_counts(decisions)
    rates = {name: Fraction(*pair) for name, pair in counts.items()}
    assert len(counts) == 36
    for task in ("camellia", "qinglan"):
        for condition in CONDITIONS:
            last = endpoints[task, condition]["candidate"]
            print(task, condition, last, counts[last])
    for task in TASKS:
        for condition in CONDITIONS:
            key = task, condition
            name = first[key]["candidate"]
            last = endpoints[key]["candidate"]
            print(task, condition, name, counts[name], last, counts[last])
    for condition in CONDITIONS:
        initial = [counts[first[task, condition]["candidate"]] for task in TASKS]
        totals = [counts[endpoints[task, condition]["candidate"]] for task in TASKS]
        print(condition, "pooled first round", sum(x[0] for x in initial), "of",
              sum(x[1] for x in initial))
        print(condition, "full qualification", sum(passed == n for passed, n in totals), "of", len(totals))
        print(condition, "pooled endpoint", sum(x[0] for x in totals), "of",
              sum(x[1] for x in totals))
        later = [row for row in read_records("additional_round_check_summaries.csv")
                 if row["condition"] == condition]
        print(condition, "four later comparisons", sum(int(row["passed"]) for row in later),
              "of", sum(int(row["total"]) for row in later))
    for omitted in (None, *TASKS):
        tasks = [task for task in TASKS if task != omitted]
        means = []
        totals = []
        for condition in CONDITIONS:
            means.append(sum(rates[endpoints[task, condition]["candidate"]] for task in tasks) / len(tasks))
            totals.append(sum(int(first[task, condition]["prompt_characters"]) for task in tasks))
        print("All tasks" if omitted is None else "Without " + omitted,
              "mean (%)", percent(means[2]),
              "gains (pp)", [percent(means[2] - value) for value in means[:2]],
              "characters saved (%)", percent(1 - Fraction(totals[2], totals[1])))
    for name in ("calibration_round1", "calibration_round2", "prospective_round1", "biscuit_round3"):
        rows = read_records(name + "_ratings.csv")
        for candidate in sorted({r["candidate"] for r in rows}):
            scores = [median(int(r[d]) for r in rows if r["candidate"] == candidate) for d in DOMAINS]
            print(name, candidate, scores)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tables-only", action="store_true",
                        help="Use recorded measurements without the PNGs.")
    args = parser.parse_args()
    artwork = verify_artwork(args.tables_only)
    decisions = verify_cards(artwork, args.tables_only)
    verify_sensitivity(artwork, decisions)
