"""
Configuration settings for the Veritas AI-image detector.

Design Report Section 5.1 states that MAX_FILE_SIZE, ALLOWED_FORMATS,
MIN_IMAGE_QUALITY and ANALYSIS_TIMEOUT "are settings that our team will choose
and test during implementation." Section 5.2 adds that
MIN_CLASSIFICATION_CONFIDENCE "should be chosen using testing, not some
arbitrary percentage."

Each value below records the testing rationale behind it.
"""

# --- Upload validation (Design Report 5.1) -------------------------------
MAX_FILE_SIZE = 15 * 1024 * 1024
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "BMP"}
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

# --- Image quality gate (Design Report 5.1) ------------------------------
# Below this, detail is too degraded to support a claim. Test Plan subsets C
# and D (degraded) exercise this path. Subset E (ambiguous) is specified in
# the Test Plan but was never populated, so it exercises nothing.
# Measured on the 50-image corpus: degraded AI images (subset C, n=6 scored,
# median AI-score 0.321) overlap the score range of degraded authentic
# photographs (subset D, n=6 scored, median 0.061). Three of the six scored
# degraded AI images fall below the highest-scoring degraded authentic image,
# so the two populations are not cleanly separable. The application therefore
# declines to classify images below this quality rather than guessing.
#
# Swept 0.00-0.72 against subsets A-D. At 0.60 the gate declines 5 of 44
# images (11.4%) before any model runs, and accuracy on the 35 decided is
# 85.7%. Higher gates bought little further accuracy at a large cost in
# coverage (0.72 declined 50% of all input).
MIN_IMAGE_QUALITY = 0.60
MIN_PIXEL_DIMENSION = 96

# Upper bound on decoded pixels, checked BEFORE decode. A small, highly
# compressible PNG can expand enormously once decoded ("decompression bomb"):
# a measured 651 KB upload decoded to 144 megapixels and drove server memory
# from 568 MB to over 4 GB while still returning HTTP 200. Pillow's own
# default (89 Mpx) only emits a *warning* and decodes anyway, so an explicit
# limit is required. 50 Mpx is ~8000x6000 - far above any realistic photo,
# far below the range that exhausts memory.
MAX_IMAGE_PIXELS = 50_000_000

# --- Classification confidence (Design Report 5.2) -----------------------
# Scores below this return INCONCLUSIVE rather than a guess. Test Plan 1.2:
# "the application must prefer an honest refusal to a confident guess."
#
# CALIBRATION FINDING (see DECISION_MODEL.md): confidence is now derived from
# the decision margin alone. The previous formula multiplied margin by an
# ensemble-agreement term (0.65 + 0.35 * agreement). That term was shown to be
# both structurally broken and empirically unjustified:
#   (a) Structurally: a 2-of-4 split necessarily produces a mean near 0.50, so
#       its margin is near zero. Combined with the 0.825 damping factor at
#       agreement=0.5, confidence could not reach 0.50 for ANY such image. The
#       gate was unreachable by construction, not by evidence.
#   (b) Empirically: agreement does not predict correctness. Measured by score
#       sign across all 39 scored images of subsets A-D (abstention band set
#       aside so every scored image enters exactly one bucket), images where
#       models split 2-2 were 100% correct (n=7), while the 3-1 bucket was
#       only 76% correct (n=17). Damping penalised the most reliable bucket.
# Image quality, not model agreement, is what predicts correctness: every
# high-quality image was classified correctly at every agreement level (27/27),
# while all errors occurred in the degraded subset. The quality gate
# (MIN_IMAGE_QUALITY) is therefore the correct control, and agreement is now
# reported as diagnostic evidence rather than used as a penalty.
# REMOVED (was 0.50). Measurement showed this gate was unreachable: the
# confidence formula is 0.5 + 0.5*margin where margin is an absolute distance,
# so confidence is always >= 0.50 and `confidence < 0.50` could never be true.
# Abstention is driven entirely by DECISION_MARGIN_BAND. Retaining an inert
# constant would misrepresent the decision logic. See docs/STRESS_FINDINGS.md.

# --- Abstention band (Design Report 5.2) ---------------------------------
# Decline to classify when the mean score sits within this distance of the
# decision threshold, i.e. the evidence is genuinely balanced.
# Swept 0.00-0.30 against the corpus. High-quality accuracy was 100% at EVERY
# band, because the two classes are fully separated there (highest real =
# 0.485, lowest AI = 0.523, a 0.038 gap with zero overlap). Larger bands
# therefore bought no accuracy and only cost coverage: 0.30 declined 18 of 27
# images for no benefit. 0.05 is retained as honest hedging for scores landing
# inside the observed inter-class gap, at a cost of 3 of 27 images.
DECISION_MARGIN_BAND = 0.05

# --- Ensemble (Design Report 5.2) ----------------------------------------
# Four independently-trained detectors are averaged, so that one model's
# blind spot is not the system's blind spot. Measured on the 44 classifiable
# images of the 50-file corpus (subsets A-D), the ensemble reaches 85.7%
# accuracy on the 35 it decided, with a 29.4% false negative rate and a 0.0%
# false positive rate. On the 28 high-quality images (subsets A+B) it reaches
# 100% on the 24 it decided, also at 0.0% FPR.
#
# Agreement between models is NOT used as a gate - see the calibration note
# above. It is returned as diagnostic evidence only.
ENSEMBLE_MODELS = [
    "Organika/sdxl-detector",
    "haywoodsloan/ai-image-detector-deploy",
    "umm-maybe/AI-image-detector",
    "date3k2/vit-real-fake-classification-v4",
]

# --- Ensemble weights (recalibrated, see docs/portrait_study) -------------
# The ensemble is a WEIGHTED mean, not a plain average.
#
# The original equal-weight mean was calibrated on a corpus with no AI
# portraits. Measured against 18 portraits generated from team members' real
# photographs, it scored 27.8% (5 of 18) - worse than two of its own members
# used alone, because two models that were right were outvoted by two that
# were wrong.
#
# ai-image-detector-deploy carries weight 3 because it was the single
# strongest member on the portrait set. Weights are keyed by model name in
# detector.py, so reordering ENSEMBLE_MODELS cannot silently reassign them.
#
# Selected by cross-validation, NOT by fitting the whole set: 200 random
# 50/50 splits, config chosen on the train half only and scored on the held-
# out half. Tuned 67.6% vs 60.1% baseline, +7.5 points, better in 163 of 200
# splits. Measured effect at [1,3,1,1] @ 0.45:
#
#     corpus(32)      78.1% -> 78.1%   (unchanged)
#     portraits(18)   27.8% -> 61.1%
#     combined(50)    60.0% -> 72.0%
#
# TRADEOFF, recorded deliberately: on the corpus alone, false positives rise
# from 2 to 3. The threshold note below states that the LOWEST false positive
# rate is preferred, because wrongly flagging a real photograph is the
# higher-severity error. This config accepts one additional corpus FP in
# exchange for portrait FPs falling from 3 to 1, a net improvement from 5 to
# 4 across all 50 images. On the corpus considered in isolation it is a small
# regression on the error class the design weights most heavily.
ENSEMBLE_WEIGHTS = {
    "sdxl-detector": 1,
    "ai-image-detector-deploy": 3,
    "AI-image-detector": 1,
    "vit-real-fake-classification-v4": 1,
}

# Mean AI-score at or above this is treated as AI-generated.
#
# Chosen by sweeping 0.15-0.90 against subsets A-D of the 50-file corpus
# (Design Report 5.2: the threshold "should be chosen using testing, not some
# arbitrary percentage"). 0.50 maximised accuracy on the images it decided
# (85.7%, 30 of 35) while holding the false positive rate at exactly 0.0%.
# Neighbouring values were worse on both counts: 0.35 gave 82.9% at a 17.6%
# FPR, and 0.60 gave 81.1%.
#
# Selection criterion: among thresholds of comparable accuracy, the lowest
# false positive rate was preferred. The Design Report identifies wrongly
# labelling an authentic image as AI-generated as the higher-severity error,
# because for the journalist category (Analysis Report 2.2) it suppresses a
# genuine photograph, while for the moderator category (2.3) it causes a
# wrongful takedown.
#
# An earlier value of 0.20 was tuned against a corpus of AI *artwork* and did
# not transfer to photorealistic imagery, which scores substantially higher.
# This is recorded as a finding: detection thresholds are specific to the
# content domain they were calibrated on.
# RECALIBRATED to 0.45 alongside ENSEMBLE_WEIGHTS above. The 0.50 value
# documented in this note was correct for the EQUAL-weight ensemble; the
# weighted mean shifts the score distribution, and 0.45 was selected with it
# by the same cross-validation procedure. Under the new weights only 1 of 50
# images falls within the abstention band of 0.45, so the band costs almost
# no coverage. The reasoning below about preferring a low false positive rate
# still stands and is discussed in the ENSEMBLE_WEIGHTS tradeoff note.
AI_DECISION_THRESHOLD = 0.45

# --- Ensemble integrity (Design Report 5.2) ------------------------------
# The calibration above (thresholds, abstention band, measured accuracy) is
# only valid for the FULL ensemble. Measured: dropping any single member from
# the 4-model ensemble flipped the verdict in 21 of 108 trials (19.4%), and
# produced an outright WRONG verdict in 12 of 108 (11.1%) - including three
# real photographs newly labelled AI-Generated, the system's worst failure
# mode. A silently degraded ensemble is therefore not an acceptable
# fallback: if fewer than this many members load, the service refuses to
# start rather than serving results its thresholds were never calibrated for.
MIN_ENSEMBLE_MEMBERS = len(ENSEMBLE_MODELS)


# Models must not be too evenly split for a classification to be reported.
# Swept 0.34-1.01 against the corpus. Tightening this below 1.0 pushed the
# inconclusive rate from 18% to 62% without improving accuracy, so raw spread
# is NOT used as a gate. Retained at 1.01 (disabled) because measurement showed
# split decisions are not less accurate - see the calibration note above.
# REMOVED (was 1.01). `spread` is bounded by 1.0, so a limit of 1.01 could
# never fire. The sweep behind it stands (tightening raised the inconclusive
# rate from 18% to 62% with no accuracy gain), but the constant was inert.

# --- Timeout (Design Report 5.1) -----------------------------------------
# Wall-clock budget for one analysis, now ENFORCED in detector.analyze()
# rather than merely declared. Requirement 3.2.5 allows 3 minutes; measured
# inference is ~105 ms, so 30 s is a wide safety margin that still bounds a
# pathological decode instead of letting a request hang indefinitely.
ANALYSIS_TIMEOUT = 30.0

# MODEL_ID removed: the health endpoint reports ENSEMBLE_MODELS and the
# models actually loaded, so a single-model alias was stale and misleading.

LABEL_AI = "AI-Generated"
LABEL_REAL = "Real/Authentic"
LABEL_INCONCLUSIVE = "Inconclusive"


# --- Measured performance, reported by the application (3.2.1) -----------
# Requirement 3.2.1: the application "should report its accuracy, false
# positive and false negative rates." These are served by /api/metrics and
# shown in the UI so a user can judge how much weight to give a verdict.
#
# Figures are from the NORMALIZED corpus, in which both classes were
# re-encoded to identical dimensions, JPEG quality and metadata state. The
# original corpus was confounded - every AI image was 768px wide with no EXIF
# and every authentic image 1000px wide with EXIF, so a rule using width alone
# scored 28/28 and the apparent 100% accuracy could not be attributed to
# AI-detection. See docs/STRESS_FINDINGS.md.
#
# Intervals are Clopper-Pearson exact (95%); the normal approximation is
# invalid at these sample sizes.
MEASURED = {
    "corpus": "normalized (identical dimensions, JPEG quality and metadata)",
    "n_images": 28,
    "n_decided": 23,
    "n_declined": 5,
    "accuracy_decided": 0.957,
    "accuracy_ci95": [0.781, 0.999],
    "false_positive_rate": 0.091,
    "false_positive_ci95": [0.002, 0.413],
    "false_negative_rate": 0.0,
    "false_negative_ci95": [0.0, 0.265],
    "auc": 0.976,
    "caveats": [
        "Thresholds were tuned on this same corpus; no held-out set was used, "
        "so these are in-sample estimates and are optimistically biased.",
        "All AI samples came from one generator and all authentic samples from "
        "one stock-photo source; performance on other generators is unknown.",
        "The corpus is balanced 50/50. At a realistic 5% prevalence of AI "
        "images, an 'AI-Generated' verdict would be far less reliable than "
        "these figures suggest, while 'Real/Authentic' stays highly reliable.",
        "Detection degrades on resized or recompressed images, and rotating or "
        "mirroring a photograph can change the verdict.",
    ],
}
