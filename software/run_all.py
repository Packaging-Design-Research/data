"""Run the rule checks, controlled ablations and data analyses from the repository."""
import argparse
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
FULL = HERE / "code" / "full"


def run(*arguments):
    subprocess.run([sys.executable, "-B", "-X", "utf8", *arguments],
                   cwd=HERE.parent, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tables-only', action='store_true',
                        help='Use recorded card measurements without checking PNG files.')
    options = parser.parse_args()
    core = FULL / "runtime" / "experiments" / "constraint_revision_v12"
    run("-m", "unittest", "discover", "-s", str(core), "-p", "test_constraint_revision.py")
    run("-m", "unittest", "discover", "-s", str(FULL / "tests"))
    for variant in ("full", "all_relations", "no_scope_guard", "no_new_history"):
        run("software/run_controlled.py", "--variant", variant)
    run("software/verify_results.py", *(["--tables-only"] if options.tables_only else []))
    run("software/verify_rating_statistics.py")


if __name__ == "__main__":
    main()
