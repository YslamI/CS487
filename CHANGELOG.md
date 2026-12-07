# Changelog

## Graded submission — 6 December 2026

Tagged **v1.0-submission**. The Final Report in
[docs/reports/](docs/reports/) describes the code at this tag. Anyone marking
this project against the report should read that tag, not `main`.

At submission the ensemble was an unweighted mean of four models with a decision
threshold of 0.50.

---

## After submission

### Ensemble recalibrated for AI portraits of real people

The equal-weight ensemble was calibrated on a corpus that contained no AI
portraits. We measured it against 18 portraits generated from team members' own
photographs, with their permission, and it scored **27.8% (5 of 18)** — worse
than two of its own members used alone. Two models that were right were
outvoted by two that were wrong.

Generation conditioned on a specific person's real photographs is the hardest
category we have tested, because the output inherits real photographic
characteristics rather than exhibiting the synthesis artefacts the models were
trained to find.

**Change:** the ensemble is now a weighted mean. `ai-image-detector-deploy`,
the strongest member on that set, carries weight 3; the other three carry
weight 1. The decision threshold moved from 0.50 to 0.45.

**Selection method:** cross-validation rather than fitting the whole set. 200
random 50/50 splits, the configuration chosen on the training half only and
scored on the held-out half. Tuned 67.6% against a 60.1% baseline, +7.5 points,
better in 163 of 200 splits. The Final Report's Section 6 names a held-out test
set as the single most useful addition to the project; this applies that method
to the selection itself.

**Measured effect:**

| Set | Before | After |
|---|---|---|
| General corpus (32) | 78.1% | 78.1% |
| AI portraits (18) | 27.8% | **61.1%** |
| Combined (50) | 60.0% | **72.0%** |

**Recorded tradeoff.** On the general corpus alone, false positives rise from 2
to 3. `config.py` states a preference for the lowest false positive rate,
because wrongly flagging an authentic photograph is the higher-severity error
for the journalist and moderator categories. Portrait false positives fall from
3 to 1, so the total improves from 5 to 4 across all 50 images, but on the
corpus considered in isolation this is a small regression on the error class the
design weights most heavily. It is recorded here rather than left for a reader
to discover.

**Consequence for the report.** Appendix B of the Final Report shows
`mean_ai = sum(values) / len(values)` and a threshold of 0.50. That excerpt is
accurate for v1.0-submission and no longer matches `main`.

Full measurement, including per-model scores and the cross-validation script, is
in [prototype/docs/portrait_study/](prototype/docs/portrait_study/).

The photographs themselves are not in the repository. The three people
photographed agreed to the study, but their likenesses are not redistributed
here.

### Repository documentation

- Root README rewritten as an entry point. It previously opened with a
  narrative of the four user categories and gave a visitor no orientation; that
  content now lives at
  [prototype/docs/user-categories-and-requirements.md](prototype/docs/user-categories-and-requirements.md).
- Every submitted project document added under [docs/reports/](docs/reports/):
  the Analysis Report, Test Plan, Design Report, Implementation Plan, Final
  Report, slide deck and video presentation, each as submitted.
- `.env` added to `.gitignore`. This repository is public, so a token committed
  in one would be live on push.
