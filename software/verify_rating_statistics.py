"""Reproduce the inter-rater agreement and paired rating analyses."""
from collections import Counter
import csv
from fractions import Fraction
from itertools import permutations, product
import json
from math import factorial
from pathlib import Path
from statistics import median

DATA = Path(__file__).resolve().parents[1] / "data"
CANDIDATES = ("Q18-v2", "Q62-v2", "Q85-v2")
RATERS = tuple(f"R{index:02d}" for index in range(1, 7))
DOMAINS = (
    "compositional_order",
    "visual_coherence",
    "information_clarity",
    "edit_satisfaction",
)


def read_records(filename):
    with (DATA / filename).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def agreement(rows):
    """Use the independent initial labels, including unresolved judgments."""
    first = Counter(row["K01_initial"] for row in rows)
    second = Counter(row["K02_initial"] for row in rows)
    count = len(rows)
    matches = sum(row["K01_initial"] == row["K02_initial"] for row in rows)
    observed = Fraction(matches, count)
    expected = Fraction(sum(first[label] * second[label] for label in first), count**2)
    return {
        "n_paired_items": count,
        "agreements": matches,
        "observed_agreement": float(observed),
        "kappa": float((observed - expected) / (1 - expected)),
    }


def doubled_ranks(row):
    """Return twice each average rank so all permutation sums use integers."""
    return tuple(2 * sum(other < score for other in row)
                 + sum(other == score for other in row) + 1 for score in row)


def rank_sum_score(ranks):
    return sum(sum(column)**2 for column in zip(*ranks))


def paired_test(rows):
    """Tie-corrected Friedman test using all within-rater label permutations."""
    n_raters, n_conditions = len(rows), len(rows[0])
    ranks = [doubled_ranks(row) for row in rows]
    observed = rank_sum_score(ranks)
    ties = sum(count**3 - count for row in rows for count in Counter(row).values())
    correction = 1 - Fraction(ties, n_raters * (n_conditions**3 - n_conditions))
    total = factorial(n_conditions)**n_raters
    extreme = sum(
        rank_sum_score(shuffled) >= observed
        for shuffled in product(*(permutations(row) for row in ranks))
    )
    if correction:
        uncorrected = (Fraction(3 * observed, n_raters * n_conditions * (n_conditions + 1))
                       - 3 * n_raters * (n_conditions + 1))
        statistic = uncorrected / correction
        effect = float(statistic / (n_raters * (n_conditions - 1)))
    else:
        statistic, effect = 0, None
    probability = Fraction(extreme, total)
    def quartiles(column):
        ordered = sorted(column)
        def interpolate(position):
            lower = position.numerator // position.denominator
            weight = position - lower
            return float(ordered[lower] + weight * (ordered[lower+1] - ordered[lower]))
        return [interpolate(Fraction((len(ordered) - 1) * q, 4)) for q in (1, 3)]

    return {
        "quartiles_by_condition": [quartiles(col) for col in zip(*rows)],
        "median_by_condition": [median(column) for column in zip(*rows)],
        "statistic": float(statistic),
        "W": effect,
        "p_exact": float(probability),
        "p_fraction": str(probability),
        "permutations": total,
    }


def main():
    checks = {
        f"calibration_round{round_number}": agreement(
            read_records(f"calibration_round{round_number}_checks.csv")
        )
        for round_number in (1, 2)
    }
    records = {
        (row["candidate"], row["rater"]): row
        for row in read_records("biscuit_round3_ratings.csv")
    }
    tests = {
        domain: paired_test([
            [int(records[candidate, rater][domain]) for candidate in CANDIDATES]
            for rater in RATERS
        ])
        for domain in DOMAINS
    }
    ordered = sorted(tests.values(), key=lambda result: Fraction(result["p_fraction"]))
    previous = Fraction(0)
    for index, result in enumerate(ordered):
        correction = Fraction(result["p_fraction"]) * (len(ordered) - index)
        previous = min(Fraction(1), max(previous, correction))
        result["p_holm"] = float(previous)
    print(json.dumps({"kappa": checks, "paired_rating_analysis": tests}, indent=2))


if __name__ == "__main__":
    main()
