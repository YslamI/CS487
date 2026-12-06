# Stress-Test Findings

Defects found by deliberately attacking the prototype, with measured evidence
and the fix applied. This supports the Final Report's test-results section:
these are failure modes the normal test plan did not reach.

---

## Finding 1 — Silent ensemble degradation (FIXED)

**Severity: High.** The system could serve miscalibrated verdicts while
reporting full health, with no signal to the user.

### What was wrong

`get_pipeline()` loaded the four ensemble members in a loop and skipped any
that failed:

```python
for mid in C.ENSEMBLE_MODELS:
    try:
        _pipes[mid] = pipeline("image-classification", model=mid, device=device)
    except Exception:
        continue          # a member that will not load is skipped, not fatal
```

Meanwhile `/api/health` reported the ensemble size from the *configuration*,
not from what actually loaded:

```python
"ensemble_size": len(C.ENSEMBLE_MODELS),   # always 4, even if 1 loaded
```

A transient network error, a gated or renamed Hugging Face repository, or a
corrupted cache would therefore produce a 3-model ensemble that still
advertised 4. The startup hook made this worse by swallowing the error
entirely (`except Exception: pass`).

This matters because every calibrated constant — the 0.50 decision threshold,
the 0.05 abstention band, the reported accuracy — was measured on the **full**
four-model ensemble. A different ensemble is a different classifier, running
thresholds that were never calibrated for it.

### Measured impact

Each of the 27 high-quality images was re-analysed with each ensemble member
removed in turn (27 x 4 = 108 trials):

| Outcome                                   | Count | Rate  |
|-------------------------------------------|-------|-------|
| Verdict changed                           | 21    | 19.4% |
| Verdict became **wrong**                  | 12    | 11.1% |
| Real photo newly labelled "AI-Generated"  | 3     | 2.8%  |

Example (A01, ground truth AI-generated):

| Ensemble  | Verdict      | Confidence |
|-----------|--------------|------------|
| 4 models  | AI-Generated | 56.4%      |
| 3 models  | AI-Generated | **75.2%**  |

Dropping one model moved confidence by 19 points on an unchanged image.
Worse cases flipped the verdict outright: B08 (a real photograph) became
"AI-Generated" when either of two members was missing — the system's most
damaging failure mode, and precisely what requirement 3.2.1's 0% false
positive target exists to prevent.

### Fix

1. **Fail loudly instead of degrading.** `MIN_ENSEMBLE_MEMBERS` (= all four)
   added to config; the loader now raises with the specific failures named,
   and clears `_pipes` so no half-loaded state persists:

   ```
   Ensemble incomplete: 3 of 4 required models loaded.
   Failures: this-org/does-not-exist-xyz: OSError.
   Refusing to serve miscalibrated results.
   ```

2. **`/api/health` reports reality.** It now returns `models_loaded` (the
   actual list), sets `status: "degraded"`, and responds **HTTP 503** when the
   ensemble is incomplete, instead of always claiming `ensemble_size: 4`.

3. **Startup no longer swallows the error** — it logs it.

4. **Per-analysis transparency:** every response now carries
   `raw_scores.models_used`, so a result is self-describing.

### Verification

- Healthy path unchanged: A01 still returns AI-Generated at 0.5643, now with
  `models_used: 4`.
- Simulated failure (one model id replaced with a non-existent repo) raises
  the RuntimeError above and leaves `_pipes` empty.
- Full end-to-end suite: **12/12 passing**, accuracy still 100% / 0% FPR.

### Why the existing tests missed it

Every test in TEST_PLAN.md Section 2 exercises the *happy* path with all four
models present. None injected a component failure. The lesson for the report:
a passing test suite shows the system works when its dependencies work — it
says nothing about behaviour under partial failure.

---

## Finding 2 — Detection is evadable by downscaling (LIMITATION, documented)

**Severity: Medium.** A user who wants to pass off an AI image can defeat
detection with a one-step resize. This is inherent to the detector family, not
a coding error, but it must be stated honestly in the report rather than left
for a reader to discover.

### Measurement

Each high-quality image was re-analysed at 100%, 50%, 35% and 25% scale
(LANCZOS resample, JPEG q=88), always staying above the 96 px minimum:

| Scale | Correct | Wrong | Inconclusive | Accuracy on decided |
|-------|---------|-------|--------------|---------------------|
| 1.00  | 24      | 0     | 4            | 100.0% (n=24)       |
| 0.50  | 18      | 1     | 9            | 94.7%  (n=19)       |
| 0.35  | 9       | 1     | 18           | 90.0%  (n=10)       |
| 0.25  | 8       | 1     | 19           | 88.9%  (n=9)        |

Targeted evasion: of 6 AI images that were correctly detected at full size,
**5 stopped being labelled AI-Generated** after a single downscale — e.g.
A00 fell from 95.99% confident AI-Generated to Inconclusive at 268x244.

### Interpretation (what is and is not broken)

The system behaves **as designed** under this attack. Resolution is a direct
input to `check_image_quality`, so shrinking an image lowers the quality score
until it trips `MIN_IMAGE_QUALITY` and the system abstains. The dominant
effect is a large rise in *Inconclusive* (4 -> 19), not a rise in wrong
answers. That is the intended trade from Test Plan 1.2: prefer an honest
refusal to a confident guess.

Two further points limit the severity:

- **No real photograph was ever falsely accused at any scale.** The 0% false
  positive property — the system's most important guarantee — held throughout.
- All three confidently-wrong results came from a **single image** (A01), the
  weakest case in the corpus: it sits closest to the decision boundary at
  full size (mean 0.5643, a 2-2 model split). Images with a clear margin did
  not flip; they went Inconclusive instead.

### Honest statement for the report

> Detection accuracy depends on image resolution. Reducing an image to 50% of
> its dimensions caused 5 of 6 correctly-detected AI images to stop being
> classified as AI-generated, usually by becoming Inconclusive rather than by
> being misclassified. The system therefore cannot be relied upon to detect
> AI-generated images that have been resized, recompressed, or taken from a
> social-media feed that performs such processing automatically. No real
> photograph was misclassified as AI-generated at any tested scale.

### Not fixed, deliberately

Lowering `MIN_IMAGE_QUALITY` to force decisions on small images would trade
honest abstention for guessing, directly contradicting the stated design
principle, and the degraded-subset analysis already showed no threshold
separates degraded AI from degraded real. The correct response is disclosure,
which is what the paragraph above provides.

---

## Finding 3 — No hidden state between requests (NEGATIVE RESULT)

Tested whether results depend on request ordering or accumulate state: 10
images were analysed to establish a baseline, then re-analysed in 3 randomly
shuffled passes (40 analyses total).

**Result: 0 mismatches.** Every image returned a byte-identical label and
confidence regardless of what preceded it. Combined with Test 2.6 (5 identical
uploads -> 1 distinct result), this supports requirement 3.2.2 (reliability /
consistency) with direct evidence rather than assumption.

---

## Finding 4 — The corpus is confounded: classes are separable by JPEG metadata alone (CRITICAL)

**This is the most important finding in the project.** It does not break the
code; it undermines what the headline accuracy number is allowed to claim.

### What was found

Subsets A (AI) and B (authentic) differ systematically in ways that have
nothing to do with whether an image is AI-generated:

| Feature | Subset A (AI, n=14) | Subset B (real, n=14) | Overlap |
|---|---|---|---|
| Image width | **768 for all 14** | **1000 for all 14** | **none** |
| JPEG quantization table | identical, sum 927 | identical, sum 3698 | **none** |
| EXIF metadata | **0 of 14 have it** | **14 of 14 have it** | **none** |

A one-line classifier that ignores the image entirely —

```python
if width == 768: return "AI"
```

— scores **28/28 (100%)** on this corpus, beating the four-model ensemble's
24/28. Any classifier sensitive to resolution or compression signature can
reach 100% here without learning anything about AI generation.

This does not prove the ensemble was cheating. It proves the corpus **cannot
distinguish** a genuine detector from one keying on encoder settings, so
"100% accuracy" could not be attributed to AI-detection on this evidence.

### The decisive experiment

Both subsets were re-encoded to remove the confound — identical dimensions
(640x640 centre-crop), identical JPEG quality (85), EXIF stripped — and the
analysis re-run. Verified afterwards: both subsets have identical geometry and
an identical quantization table (sum 2775, 0 EXIF).

| Metric | Original (confounded) | Normalized |
|---|---|---|
| Accuracy on decided | **100.0%** (24/24) | **95.7%** (22/23) |
| False positives | 0 | **1** (B08 at 0.712) |
| Mean score, AI images | 0.742 | 0.753 |
| Mean score, real images | 0.221 | 0.276 |
| Class separation gap | **+0.038 (no overlap)** | **-0.194 (overlap)** |
| **AUC** | 1.000 | **0.976** |

### What this means — both halves matter

**The detector is real.** AUC 0.976 with AI images averaging 0.753 against
0.276 for authentic ones, on images stripped of every encoding cue, is strong
evidence that the ensemble responds to image content. The system is not a
metadata classifier in disguise.

**But the headline number was inflated by the corpus.** Perfect separation and
the 0% false-positive rate were partly artefacts of how the two subsets were
collected. Once that is removed, accuracy falls to 95.7% and the first false
positive appears. 95.7% with AUC 0.976 is still a good result — it is simply
an honest one.

### Statement for the report

> Our initial corpus was confounded: all AI samples were 768-pixel-wide JPEGs
> at quality 95 with no EXIF data, while all authentic samples were
> 1000-pixel-wide JPEGs at quality 80 carrying EXIF tags. A classifier using
> image width alone scores 28/28 on it. We therefore re-encoded both classes
> to identical dimensions, quality and metadata state and repeated the
> evaluation. Accuracy on decided images fell from 100% (24/24) to 95.7%
> (22/23) with one false positive, and AUC was 0.976. We report the normalized
> figure as our accuracy estimate; the original 100% is not attributable to
> AI-detection, because a non-semantic feature explains it equally well.

---

## Finding 5 — A real photograph can be falsely accused by rotating it (CRITICAL)

Rotating or mirroring an authentic photograph — operations that destroy **no
information whatsoever** — flips it to a confident "AI-Generated" verdict.

### Reproduction (B08, an authentic photograph)

| Input | Verdict | Confidence | mean_ai |
|---|---|---|---|
| Original | Real/Authentic | 0.5551 | 0.4449 |
| **Rotated 180 degrees** | **AI-Generated** | **0.6734** | 0.6734 |
| **Mirrored horizontally** | **AI-Generated** | **0.5674** | 0.5674 |

Measured across all authentic photographs, 2 attacks each (28 trials):
**3 false accusations**. The cause is that `ai-image-detector-deploy` swings
from 0.0437 to 0.9344 on the same pixels rotated 180 degrees — the member
models are not orientation-invariant, and nothing in the ensemble notices.

This breaks the system's primary promise ("never falsely accuse a real
image") and its secondary one, since it reports a confident classification
rather than Inconclusive.

### Tested fix: orientation test-time augmentation

Score each image in all four orientations and average:

| Configuration | False positives under attack (28 trials) |
|---|---|
| Current (single orientation) | **3** |
| TTA (mean of 4 orientations) | **0** |
| TTA + abstain when orientations disagree | **0** |

TTA eliminates all three false accusations by converting them to
Inconclusive. On unattacked images it costs 2 of 27 in coverage (24 -> 22
decided) and accuracy stays 100%. The trade is 4x inference cost
(~105 ms -> ~420 ms), still far inside requirement 3.2.5's 3-minute budget.

**Not applied by default**, because it is a design decision for the team
rather than an unambiguous bug fix: it trades coverage and latency for
robustness. The measurement is recorded here so the choice can be made on
evidence, and the attack is disclosed either way.

---

## Finding 6 — Fixes applied for defects found by audit

| # | Defect | Severity | Fix | Verified |
|---|---|---|---|---|
| 1 | Unparseable model labels silently returned `0.0` — the strongest "authentic" vote. One bad member dragged a unanimous 0.95 ensemble to 0.71. | High | `_ai_score` raises `LabelFormatError`; member is dropped, and the request fails loudly if fewer than 4 usable scores remain. | `LABEL_0/LABEL_1` and empty predictions now raise instead of voting. |
| 2 | Quality-gated images reported a **fabricated model tally** ("Of the 1 models, 0 judged… 1 judged it authentic") when **zero** models had run (`raw_scores: {}`, `elapsed_ms: 0`). | High | `n_models` defaults to 0; a dedicated branch states plainly that no model ran. | Response now reads "This image was not analysed by the detection models…". |
| 3 | **Decompression bomb**: a 541 KB PNG decoded to 144 Mpx, returned HTTP 200, and drove memory past 4 GB. Oversized images returned HTTP 500. | **Critical** | `MAX_IMAGE_PIXELS = 50_000_000` checked from the header *before* decode; `DecompressionBombError` mapped to `UploadError`. | Same file now returns **HTTP 400 in 0.01 s**: "144 megapixels; maximum 50 megapixels". |
| 4 | Server-side faults (model OOM, device error) were reported as **HTTP 400**, telling users to "choose a different file" for a fault that was not theirs. | High | New `AnalysisError` -> **HTTP 500** with an accurate message; exception logged. | Distinct type and handler in place; 500 path now logs. |
| 5 | Blocking inference ran on the async event loop: one large upload stalled every other client (health latency 0.5 ms -> 838 ms; concurrent analyses fully serialized). | High | `api_analyze` declared `def` instead of `async def`, so FastAPI runs it in a threadpool. | Health latency during an in-flight analysis: **9.8 ms** (was 838 ms), ~85x better. |
| 6 | UI claimed uploads are "never stored on the server", but Starlette spools any upload over 1 MiB to a temp file before the handler runs — so the claim was false for most photos. | Medium | Wording corrected to an accurate guarantee: analysed for the request only, no copy retained. | Spool threshold confirmed at 1,048,576 bytes. |

Full end-to-end suite after all six fixes: **12/12 passing**, accuracy
unchanged (24 decided, 100%, 0% FPR on the original corpus).

---

## Finding 7 — Claims that did not reproduce (corrections)

An independent recomputation from the raw CSVs reproduced most published
numbers exactly — including the whole agreement-vs-accuracy analysis, the
0.038 separation gap, and the 21/28 -> 24/28 improvement. These did not:

1. **"Subset D median 0.12"** — actual median **0.0612**; the stated
   0.12-0.19 range is really 0.006-0.335.
2. **"4 of 8 degraded AI images scored below the highest degraded real"** —
   only 6 of 8 were ever scored (two were quality-gated), and the correct
   count is **3 of 6**.
3. **"No threshold separates degraded AI from degraded real"** — too strong.
   AUC is **0.778**, and a threshold near 0.20 reaches 75% in-sample. The
   right argument is that doing so would push authentic photos scoring
   0.25-0.48 into the AI class, creating the higher-severity error — and that
   75% cross-validates to only 58%.
4. **"+-13 points"** — the normal approximation is invalid at these sample
   sizes. Correct Clopper-Pearson 95% intervals: accuracy 24/24 =
   **[85.8%, 100%]**; FPR 0/12 = **[0%, 26.5%]**; FNR 0/12 = **[0%, 26.5%]**.
   By the rule of three, zero errors in 24 trials is consistent with a true
   error rate up to 12.5%.
5. **Corpus description "A=15, B=15, F=7"** — the real counts are
   **14/14/8/8/6 = 50**, matching the manifest exactly. (A `manifest.json`
   file inside each subset directory inflates a naive `ls` count by one.) The
   data is consistent; the prose describing it was not.

### Also worth stating: in-sample tuning

The decision threshold, abstention band and quality gate were all selected by
sweeping against the same 50 images used to report accuracy. There is no
held-out set. Leave-one-out cross-validation of the selection procedure gives
**96.3%** on high-quality images (vs 100% in-sample) and **58.3%** on degraded
images (vs 87.2%) — a ~29-point optimism on the degraded subset.

### Base rates

The corpus is balanced 50/50, but real-world AI prevalence is much lower. At
5% prevalence, a detector at 90% sensitivity and 90% specificity — well within
the confidence intervals above — yields a positive predictive value of about
**32%**: roughly two of every three "AI-Generated" verdicts would be wrong,
while "Real/Authentic" verdicts stay ~99% reliable. **The system is far more
trustworthy when it says an image is authentic than when it says it is AI.**
That asymmetry belongs in the report and in the interface.
