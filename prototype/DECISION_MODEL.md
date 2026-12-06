# Decision Model Calibration

This note records how the confidence and abstention logic was calibrated, and
why the earlier design was changed. It supports Design Report §5.2, which
requires that thresholds "be chosen using testing, not some arbitrary value."

> **Scope note — read this first.** Every figure in this note was measured on
> the ORIGINAL corpus, before the encoding confound documented in
> [docs/STRESS_FINDINGS.md](docs/STRESS_FINDINGS.md) Finding 4 was discovered
> and removed. On that corpus the two classes were perfectly separated and
> accuracy on decided images was 100%. On the re-encoded (normalized) corpus
> the classes overlap and accuracy is 95.7% (22 of 23) with one false positive.
>
> **The normalized figures in README.md and `/api/metrics` are the project's
> accuracy claim. The figures below are retained because they are the evidence
> the abstention logic was calibrated on — not as a performance result.**

## The defect found

Confidence was originally computed as:

    confidence = (0.5 + 0.5 * margin) * (0.65 + 0.35 * agreement)

where `agreement` is the fraction of the 4 ensemble models on the majority side
(0.5, 0.75 or 1.0). This damping term was wrong on two independent grounds.

### 1. Structurally unreachable

When models split 2-2, `agreement = 0.5`, so the damping factor is
`0.65 + 0.35(0.5) = 0.825`. To clear the 0.50 confidence gate, an image needed

    (0.5 + 0.5 * margin) * 0.825 >= 0.50   =>   margin >= 0.212

i.e. a mean score at or beyond 0.606 / 0.394. But a 2-2 split necessarily
produces a mean near 0.50, so its margin is near zero. **No 2-2 split could ever
be classified, regardless of the evidence.** The gate was closed by
construction, not by measurement.

### 2. Empirically unjustified

Agreement was assumed to indicate reliability. Measured against ground truth on
the project corpus, it does not:

| Model agreement | Correct | Wrong | Accuracy | n  |
|-----------------|---------|-------|----------|----|
| 2-2 (0.50)      | 7       | 0     | **100%** | 7  |
| 3-1 (0.75)      | 13      | 4     | 76%      | 17 |
| 4-0 (1.00)      | 14      | 1     | 93%      | 15 |

The most-damped bucket was the *most* accurate. The penalty was inverted.

## Why split decisions are accurate

Inspecting a 2-2 case (A01) shows the mechanism:

    sdxl-detector                    0.9316
    ai-image-detector-deploy         0.9999
    AI-image-detector                0.3248
    vit-real-fake-classification-v4  0.0010
    -> mean 0.5643, ground truth: AI-generated, classified correctly

The models are not uncertain; they are *confidently opposed*, each near its own
saturation point. Averaging is precisely what recovers the correct answer from
decorrelated errors — the reason an ensemble is used at all. Penalising this
case discarded the ensemble's main benefit at the moment it was working.

## What actually predicts correctness

Image quality, not model agreement:

| Subset        | Agreement 0.5 | 0.75      | 1.0       |
|---------------|---------------|-----------|-----------|
| High quality  | 100% (n=6)    | 100% (11) | 100% (10) |
| Degraded      | 100% (n=1)    | 33% (6)   | 80% (5)   |

Every high-quality image was classified correctly at every agreement level
(27/27). All errors live in the degraded subset. `MIN_IMAGE_QUALITY` is
therefore the correct control, and it already exists.

## Class separation on high-quality images (original corpus — superseded)

The two classes do not overlap:

- Highest real score: **0.485**
- Lowest AI score:   **0.523**
- Gap: **0.038**, zero overlap

Decision by sign alone is 27/27 correct. Abstention on these images buys no
accuracy; it only costs coverage.

## Abstention band sweep

Declining when `|mean - 0.5| < band`:

| band | HQ decided | HQ accuracy |
|------|------------|-------------|
| 0.00 | 27/27      | 100%        |
| 0.05 | 24/27      | 100%        |
| 0.10 | 21/27      | 100%        |
| 0.20 | 19/27      | 100%        |
| 0.30 |  9/27      | 100%        |

Accuracy is flat at 100% because the classes are separated. `0.05` is retained
as honest hedging for any score landing inside the observed 0.038 inter-class
gap — a margin the corpus cannot rule out on a larger sample — while giving up
only 3 images. A wider band would discard correct answers for no measured gain.

## Resulting change

    confidence = 0.5 + 0.5 * margin          # margin only
    inconclusive if |mean - threshold| < DECISION_MARGIN_BAND (0.05)

Agreement is still computed and returned as **diagnostic evidence** to the user,
but no longer penalises the score.

## Measured effect (live HTTP API; 28 high-quality images from the 50-file corpus)

| Metric                  | Before | After |
|-------------------------|--------|-------|
| High-quality decided    | 21/28  | **24/28** |
| High-quality accuracy   | 100%   | **100%** |
| False positive rate     | 0%     | **0%** |
| False negative rate     | 0%     | **0%** |
| Declined (high quality) | 7      | **4**  |
| Invalid files refused   | 6/6    | 6/6   |
| Latency (median)        | 106 ms | 105 ms |

End-to-end suite: **12/12 passing** before and after.

The 4 remaining high-quality declines are legitimate: one fails the image
quality gate (score 0.553 < 0.60), three sit inside the boundary band.

## Later correction to this section

Removing the agreement damping did **not** make the 0.50 confidence gate
reachable. `confidence = 0.5 + 0.5 * margin`, with `margin` an absolute
distance, is always >= 0.50, so `confidence < MIN_CLASSIFICATION_CONFIDENCE`
could never be true on any input. The constant was therefore removed from
`config.py` entirely rather than retuned, along with the model-spread gate
(`MAX_MODEL_DISAGREEMENT`, set to 1.01 while `spread` is bounded by 1.0).
Abstention is driven solely by `MIN_IMAGE_QUALITY` and `DECISION_MARGIN_BAND`.
See docs/STRESS_FINDINGS.md.

## Limitation

The degraded subset (C+D) remains at 54.5% accuracy on the 11 images it
decided, with a 100% false negative rate: no degraded AI image was correctly
identified. This is **not fixable by tuning**. Degraded AI scores (subset C,
n=6 scored, median 0.321, range 0.013–0.523) overlap degraded authentic scores
(subset D, n=6 scored, median 0.061, range 0.006–0.335), and 3 of the 6 scored
degraded AI images fall below the highest-scoring degraded authentic image.

A threshold near 0.20 does reach 75% in-sample (degraded AUC = 0.778), so it is
too strong to say no threshold separates them. But such a threshold would push
authentic photographs scoring 0.25–0.48 into the AI class — the
higher-severity error — and that 75% cross-validates to only 58%. The system
declines rather than guesses, consistent with Test Plan §1.2: "the application
must prefer an honest refusal to a confident guess."

Sample sizes are small. The normal approximation is invalid at these sizes, so
no symmetric "±N points" error bar is meaningful; exact Clopper-Pearson 95%
intervals are reported in README.md and by `/api/metrics` instead. These
figures are evidence of correct behaviour, not precise accuracy claims.
