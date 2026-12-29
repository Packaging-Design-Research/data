Relation-constrained prompt revision for local image editing in multi-panel packaging
==================================================================================

Xiaoqing Chen, Juanfen Wang, Anqi Duan, Luyao Jiang and Xiao Rui
PeerJ Computer Science, manuscript 155969
Project repository https://github.com/Packaging-Design-Research/data

Overview
--------
A local edit on a flat packaging design can affect other panels, folds and
lettering. The software links each editable attribute to the relations it
can affect. It selects the relevant instructions, checks edit permissions
and carries confirmed constraints forward. Reviewers evaluate all applicable
requirements, including those omitted from the current prompt.

The study compares basic local editing, a full preservation checklist and
relation-constrained revision. The software experiments test the revision
rules. The artwork comparison examines results of image generation and
professional review. The two types of evidence have separate inputs.

Files and data coverage
-----------------------
artwork/ contains five source designs and 24 original candidate PNGs.
artwork-index.csv gives their paths, sizes and SHA-256 hashes.
data/ contains the original checklists, individual ratings, prompt texts,
English translations, measurement records, reassessments and summaries.
CODEBOOK.txt explains every field and the relationship between stages.
The separate cases/ folder in the project repository covers the illustrative
design cases. It has 38 candidates, 24 distinct reference PNGs and the
ordered links between them. See cases/case_index.csv for original prompts
and English briefs. These images correspond to Figures 2–5. The two
original author comments are in cases/author_feedback.csv. The other
18 initial critiques are unavailable as separate transcripts.
The three PeerJ supplements cover the quantitative comparison and software.

Of the 36 image-generation runs, 24 have original images, prompts and
item-level checks here. These comprise 12 calibration runs, nine first-round
prospective runs and three second-round biscuit runs. For the 12 later
candidates with the suffix -v2, the files contain author-confirmed totals
for 204 requirements. The original PNGs, prompts and individual decisions
for those 12 runs are absent. The third-round biscuit candidates have
individual ratings and recorded boundary coordinates. Other later ratings
are available as medians. The P87 reassessment is available as a total.
The initial item-level decisions are preserved separately.

All table headers, calibration and prospective task keys, codebooks,
documentation, workflow code comments, and analysis scripts are in English.
Verbatim original Chinese prompts, two original author comments, and frozen
software-test input fixtures (data/submitted_prompts.csv, cases/case_index.csv,
cases/author_feedback.csv, software/inputs/F01_A.json through F03_B.json, and
the archived 03-D/04-D/04-E prompt fixtures) retain their original strings
strictly because exact Unicode character counts depend on them. Read
data/prompt_translations.csv, data/criteria_en.csv, data/clauses_en.csv, and
the brief_en and comment_en columns in cases/ for full English equivalents.
Open the CSV files as UTF-8 with a header row and comma delimiter. Use a CSV
reader that supports embedded line breaks in quoted cells.

Software
--------
software/code/full/ contains the core rule implementation, the workflow
implementation, their tests and the case inputs needed by those tests.
The other three code directories each remove one operation for comparison.
software/inputs/ contains six fixed task states and a non-image test fixture.
software/manifest.json records the seed, the number of permutations and
the input and implementation hashes. Keep the original directory layout.
The scripts operate locally. They require neither an API key nor a network
connection after installation. They do not call a generative model.

Getting started
---------------
Download the repository as a ZIP and extract it. For the PeerJ supplements,
extract Data S1, Data S2 and Code S1 into the same empty directory, merging
the artwork and data folders. The top-level directory must contain this
README, artwork-index.csv, artwork/, data/, software/ and requirements.txt.

Use Python 3.12 with pip. The manuscript reports Python 3.12.14 for the
original exact test. The distributed scripts were checked with Python 3.12.4
and Pillow 10.4.0. From the directory containing this file, run

    python -m venv .venv

Activate the environment on Windows PowerShell with

    .\.venv\Scripts\Activate.ps1

On macOS or Linux use

    source .venv/bin/activate

Install the sole external dependency and run the full analysis.

    python -m pip install -r requirements.txt
    python -B -X utf8 software/run_all.py

Run without the Python -O flag so the input checks remain active.
The runner prints the tests, counts and statistical results to the console.
It writes the controlled runs to software/results/<variant>/. Repeated runs
replace those generated files. The supplied inputs remain unchanged.
If cases/ is present, the runner also checks the case image hashes.
The case files are optional for the software and quantitative analyses.

To inspect the individual analyses separately, use

    python -B -X utf8 software/run_controlled.py --variant full
    python -B -X utf8 software/verify_results.py
    python -B -X utf8 software/measure_cards.py
    python -B -X utf8 software/verify_rating_statistics.py

The first command also accepts all_relations, no_scope_guard or
no_new_history in place of full. With Code S1 alone, run the first and last
commands. For the numerical analyses without the artwork, use
    python -B -X utf8 software/run_all.py --tables-only
This option verifies the rules and recomputes the statistics using the
recorded measurement values. It omits PNG hash checks and pixel extraction.
All commands run from the repository root.

Methods and expected results
----------------------------
1. The runner executes 22 core rule tests and 57 workflow tests. It then
   tests three tasks with two input states each. Each state has two editable
   attributes, giving three nonempty scopes. It permutes each of the 18
   inputs 32 times using seed 20261016. The structured checks, qualification
   outcomes and character counts agree for all 576 permutations per variant.
   The order of words and clauses can change.

2. Inspect summary.json for each configuration. The full method uses
   60 relation clauses and 5,967 characters. Including all relations gives
   84 clauses and 6,837 characters. Removing scope checks admits 12
   unauthorized edits. Removing retention drops 12 new confirmations.
   The individual traces and CSV files show the underlying decisions.

3. verify_results.py checks 29 image hashes, counts the original prompt
   characters, applies the recorded reassessments and combines the available
   initial decisions with the later totals. It compares the three designated
   prospective endpoints and repeats the calculation with one task omitted
   at a time. The pooled counts are 48/51, 48/51 and 50/51 in the order
   basic, checklist and relation-constrained. The relation-constrained
   prompts are 16.99% shorter than the first-round full checklists. The
   unweighted mean of the three endpoint pass rates is 97.92% for that method.

4. measure_cards.py computes threshold crossings directly from P45, P49 and
   P71. verify_results.py checks the later dimensions from recorded boundaries.
   The zero-tolerance criterion is applied before rounding. See CODEBOOK.txt
   for the distinction between image measurements and recorded coordinates.

5. verify_rating_statistics.py computes unweighted Cohen's kappa for the
   initial calibration decisions. For the third biscuit round it computes
   medians, interpolated quartiles, the tie-corrected Friedman statistic,
   Kendall's W and Holm-adjusted probabilities across four dimensions.
   It enumerates all 46,656 within-rater permutations. For edit satisfaction,
   the statistic is 9, W is 0.75 and the adjusted probability is 0.03292.
   These are omnibus comparisons of the three evaluated designs.

Citation and reuse
------------------
Cite Chen X, Wang J, Duan A, Jiang L and Rui X. Relation-constrained
prompt revision for local image editing in multi-panel packaging.
PeerJ Computer Science manuscript 155969. Include the repository URL
above, the release identifier, and the Zenodo archive DOI
(concept DOI https://doi.org/10.5281/zenodo.25747813, which resolves to
the latest archived version).
This release is shared under the Creative Commons Attribution 4.0
International (CC BY 4.0) license; see LICENSE. For questions about reuse
or contributions, contact the corresponding author.
