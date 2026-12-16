# Artwork and data for relation-constrained packaging image editing

Supporting artwork and data for *Relation-constrained prompt revision for local image editing in multi-panel packaging*.

## Original artwork

The artwork directory contains 24 generated candidate PNGs and five source PNGs from the study archives. The image bytes were preserved. The [image index](artwork-index.csv) lists the candidate ID, task, stage, dimensions, and SHA-256 digest.

| Path | Contents |
| --- | --- |
| artwork/calibration/source | Source artwork for the Camellia and Qinglan calibration tasks |
| artwork/calibration/round-1 | Six first-round calibration candidates (C series) |
| artwork/calibration/round-2 | Six second-round calibration candidates (N series) |
| artwork/prospective/source | Source artwork for soap, biscuits, and postcards |
| artwork/prospective/round-1 | Nine first-round prospective candidates (P series) |
| artwork/prospective/biscuit-round-2 | Three candidates from the original biscuit continuation (Q series) |

## Evaluation and measurement

- [Calibration checks](data/calibration_round1_checks.csv) and [second-round calibration checks](data/calibration_round2_checks.csv) include independent judgments by K01 and K02 and the final decision for each item. The source task labels 甲 and 乙 refer to Camellia and Qinglan, respectively.
- [First-round prospective checks](data/prospective_round1_original_checks.csv) and [original second-round biscuit checks](data/biscuit_round2_checks.csv) are historical item-level records. F01, F02 and F03 refer to plant soap, cereal biscuits and the city postcard, respectively.
- The coded rating files contain individual scores on four dimensions. The calibration and prospective first-round files preserve the archived ratings at those stages. The biscuit round-three file gives the six coded assessors' scores for Q18-v2, Q62-v2 and Q85-v2.
- [Biscuit-card measurements](data/biscuit_card_measurements.csv) give continuous-boundary coordinates in pixels and the center and size decisions. Fractional entries preserve exact values. The first-round checks retain the original judgments. The manuscript applies the later continuous-boundary reassessment.
- [Additional-round check summaries](data/additional_round_check_summaries.csv) contain author-confirmed totals for each v2 candidate. The original v2 images and the corresponding full item-level records are outside the coverage of this archive. The C, N, P, and Q images above keep their original IDs.

## Scope

This repository covers the artwork and evaluation data described above. The rule implementation and analysis code are handled separately under the manuscript's submission plan. Author confirmation of release rights and any applicable access conditions should precede public distribution.
