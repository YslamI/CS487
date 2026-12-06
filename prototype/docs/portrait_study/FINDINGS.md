# Portrait detection study

Measured 2026-12-06. Not applied to the shipped system.

## What was tested

18 portraits of three team members (15 AI-generated from their own
photographs, 3 authentic), plus the existing 32-image normalized corpus
(subsets A, B, C). 50 images total, all run through the live API with
per-model scores recorded.

The AI portraits were produced by generators conditioned on real photographs
of the subject, not from text prompts. Consent was obtained from all three
people before their likenesses were used.

## Result

The four-model equal-weight ensemble scores 78.1% on the original corpus but
27.8% on these portraits. Seven portraits generated from one member's photos
were missed without exception.

Per-model accuracy on the 18 portraits:

| model | correct |
|---|---|
| ai-image-detector-deploy | 11/18 |
| vit-real-fake-classification-v4 | 11/18 |
| sdxl-detector | 6/18 |
| AI-image-detector | 2/18 |
| **ensemble (equal weights)** | **5/18** |

The ensemble performs worse than two of its own members. sdxl-detector is
anti-correlated on this class: it scored 1.00 on an authentic photograph and
0.0001 on an AI one.

The two subgroups need different models. vit catches 8/8 of one member's
AI portraits but 1/7 of another's; deploy catches 4/7 of the latter. No single
model handles both, which argues for an ensemble but not an equal-weight one.

## Proposed recalibration (NOT applied)

Weights [sdxl=1, deploy=3, umm=1, vit=1], threshold 0.45.

| | current | proposed |
|---|---|---|
| corpus (32) | 78.1% | 78.1% |
| portraits (18) | 27.8% | 61.1% |
| combined (50) | 60.0% | 72.0% |
| false positives | 5 | 4 |

Cross-validated over 200 random 50/50 splits, selecting the configuration on
the training half only: +7.5 points mean gain on held-out data, better in
163/200 splits. The gain is not an artefact of fitting.

## Before this could ship

1. The abstention band needs re-deriving. Under the proposed weights only
   1 of 50 images falls within +/-0.05 of the threshold, so the band would
   effectively stop firing. It likely needs widening to about +/-0.10.
2. Every reported figure assumes equal weights: 95.7% accuracy, AUC 0.976,
   the Clopper-Pearson interval, and the 19.4% ablation result. All would
   need re-measuring.
3. detector.py documents that the threshold and band were calibrated on all
   four members, and refuses to run a partial ensemble. That rationale needs
   updating, as does the UI text describing the four models as equally
   averaged.

## About the images

The 18 images behind this study are **not committed**. They are identifiable
photographs of three team members, including AI-generated versions of their
faces. All three gave permission for the study itself, but their likenesses
are not redistributed with the repository. This follows the same reasoning as
the Pexels photographs excluded in .gitignore.

The images are kept locally outside the repository. `results.json` holds the
per-model score for every one of them, so the analysis here can be checked
without the images themselves. Re-running the measurement from scratch
requires access to the originals.

## Limits

50 images, only 16 authentic. Three people, two generators. The weight of 3
is what a grid search returned, not a principled value; anything from 3 upward
performs identically on this data. Treat the portrait figures as a signal
about a weakness, not as a calibrated error rate.
