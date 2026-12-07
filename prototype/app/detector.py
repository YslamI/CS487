"""
Detection engine. Implements Design Report 5.1 (AnalyzeImage) and
5.2 (BuildResult).
"""
from __future__ import annotations
import io, math, os, time
from dataclasses import dataclass, asdict
from typing import Optional

import numpy as np
import torch
from PIL import Image, ImageFilter, UnidentifiedImageError

from . import config as C


class UploadError(Exception):
    """Raised for a file the application refuses before analysis (3.1.7)."""


class AnalysisError(Exception):
    """
    Raised when analysis fails for a SERVER-side reason (model fault, OOM,
    device error). Distinct from UploadError so the API can answer 500 rather
    than telling the user their file was bad when it was not.
    """


class LabelFormatError(Exception):
    """Raised when a model's output labels cannot be interpreted."""


@dataclass
class Result:
    label: str
    confidence: Optional[float]
    explanation: str
    quality_note: str
    quality_score: float
    inconclusive: bool
    raw_scores: dict
    elapsed_ms: int
    width: int
    height: int

    def to_dict(self):
        return asdict(self)


_pipes: dict[str, object] = {}

_AI_KEYWORDS = ("artificial", "fake", "generated")
_REAL_KEYWORDS = ("real", "human")


def get_pipeline():
    """Load every ensemble member once and reuse them."""
    global _pipes
    if not _pipes:
        from transformers import pipeline
        device = "mps" if torch.backends.mps.is_available() else "cpu"
        failed = []
        for mid in C.ENSEMBLE_MODELS:
            try:
                _pipes[mid] = pipeline("image-classification", model=mid, device=device)
            except Exception as e:
                failed.append(f"{mid}: {type(e).__name__}")
        # A partially-loaded ensemble is NOT a safe fallback. The decision
        # threshold and abstention band were calibrated on all four members;
        # with one missing, 19.4% of verdicts flip and 11.1% become wrong
        # (measured). Fail loudly instead of serving miscalibrated results.
        if len(_pipes) < C.MIN_ENSEMBLE_MEMBERS:
            _pipes.clear()
            raise RuntimeError(
                f"Ensemble incomplete: {len(C.ENSEMBLE_MODELS) - len(failed)} of "
                f"{C.MIN_ENSEMBLE_MEMBERS} required models loaded. "
                f"Failures: {'; '.join(failed) or 'none reported'}. "
                f"Refusing to serve miscalibrated results."
            )
    return _pipes


def _ai_score(preds) -> float:
    """Collapse one model's output to a single probability that the image is AI."""
    for p in preds:
        label = p["label"].lower()
        if any(k in label for k in _AI_KEYWORDS) and not any(k in label for k in _REAL_KEYWORDS):
            return float(p["score"])
    for p in preds:
        label = p["label"].lower()
        if any(k in label for k in _REAL_KEYWORDS):
            return 1.0 - float(p["score"])
    # No label matched either vocabulary. Returning 0.0 here would be a bug:
    # 0.0 is not "unknown", it is the strongest possible "authentic" vote, and
    # it would be averaged into the ensemble at full weight. Measured: one
    # unparseable member dragged a unanimous 0.95 ensemble down to 0.71.
    # Signal the failure instead so the caller can drop this member.
    raise LabelFormatError(
        f"Model returned unrecognised labels: {[p.get('label') for p in preds]}"
    )


# --- Design Report 5.1: validation ---------------------------------------

def validate_and_open(raw: bytes, filename: str) -> Image.Image:
    """Reject bad input before any analysis. Returns a decoded RGB image."""
    if raw is None or len(raw) == 0:
        raise UploadError("The selected file is empty.")

    if len(raw) > C.MAX_FILE_SIZE:
        mb = C.MAX_FILE_SIZE / (1024 * 1024)
        raise UploadError(f"File exceeds the {mb:.0f} MB upload limit.")

    ext = os.path.splitext(filename or "")[1].lower()
    if ext and ext not in C.ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(e.lstrip(".") for e in C.ALLOWED_EXTENSIONS))
        raise UploadError(f"Unsupported file type '{ext}'. Allowed: {allowed}.")

    # Verify by content, not extension (Design Report 5.1).
    try:
        probe = Image.open(io.BytesIO(raw))
        fmt = (probe.format or "").upper()
        probe_size = probe.size
        probe.verify()
    except Image.DecompressionBombError:
        raise UploadError("Image dimensions are too large to process safely.")
    except (UnidentifiedImageError, OSError, ValueError):
        raise UploadError("The file is not a readable image, or it is corrupted.")

    if fmt not in C.ALLOWED_FORMATS:
        raise UploadError(f"Unsupported image format '{fmt or 'unknown'}'.")

    # Decompression-bomb guard. Image.open() reads only the header, so this
    # runs BEFORE any pixel data is decoded. Without it a small file can
    # expand to gigabytes of RAM (measured: 651 KB -> 144 Mpx -> 4+ GB RSS).
    pixels = probe_size[0] * probe_size[1]
    if pixels > C.MAX_IMAGE_PIXELS:
        raise UploadError(
            f"Image is too large to analyse ({probe_size[0]}x{probe_size[1]} = "
            f"{pixels / 1e6:.0f} megapixels; maximum "
            f"{C.MAX_IMAGE_PIXELS / 1e6:.0f} megapixels)."
        )

    try:
        img = Image.open(io.BytesIO(raw))
        img = img.convert("RGB")
        img.load()
    except Image.DecompressionBombError:
        raise UploadError("Image dimensions are too large to process safely.")
    except (OSError, ValueError):
        raise UploadError("The image could not be decoded; the file may be truncated.")

    if img.width < C.MIN_PIXEL_DIMENSION or img.height < C.MIN_PIXEL_DIMENSION:
        raise UploadError(
            f"Image is too small to analyse "
            f"({img.width}x{img.height}; minimum {C.MIN_PIXEL_DIMENSION}px per side)."
        )
    return img


# --- Design Report 5.1: CheckImageQuality --------------------------------

def check_image_quality(img: Image.Image) -> tuple[float, str]:
    """
    Estimate whether the image carries enough detail to support a claim.
    Combines resolution against high-frequency detail, which collapses under
    repeated compression and heavy downscaling.
    """
    g = np.asarray(img.convert("L"), dtype=np.float32)
    edges = np.asarray(img.convert("L").filter(ImageFilter.FIND_EDGES), dtype=np.float32)
    detail = float(edges.std()) / 64.0
    pixels = img.width * img.height
    res_term = min(1.0, math.log10(max(pixels, 1) / 9216.0 + 1.0) / 2.0)
    variance = min(1.0, float(g.std()) / 64.0)
    score = max(0.0, min(1.0, 0.5 * res_term + 0.3 * min(detail, 1.0) + 0.2 * variance))

    if score < C.MIN_IMAGE_QUALITY:
        note = ("Image detail is low (likely heavily compressed, re-shared, or "
                "downscaled), which limits how reliably it can be assessed.")
    elif score < 0.55:
        note = "Image detail is moderate; the assessment is usable but not ideal."
    else:
        note = "Image detail is sufficient for assessment."
    return score, note


# --- Design Report 5.2: explanation --------------------------------------

def build_explanation(label: str, confidence: float, quality: float, inconclusive: bool,
                      votes_ai: int = 0, n_models: int = 0) -> str:
    """
    Describe only what this model can support. Design Report 5.2: "If the model
    does not provide enough information for a specific visual explanation, the
    application should say that rather than make up details."
    """
    # No model ran (e.g. the image failed the quality gate before analysis).
    # Previously this path defaulted to n_models=1 and reported a vote tally
    # for inference that never happened - a fabricated measurement, and the
    # exact "make up details" failure Design Report 5.2 forbids.
    if n_models == 0:
        return ("This image was not analysed by the detection models: its "
                "visual detail was too low for an assessment to be meaningful, "
                "so no classification is reported. No model scores were "
                "produced for it.")

    basis = (f"This assessment combines {n_models} independently trained detection "
             f"models. Each returns a whole-image judgement rather than a map of "
             f"specific regions, so the result below describes the strength and "
             f"consistency of the signal, not named artefacts in the picture.")
    tally = (f"Of the {n_models} models, {votes_ai} judged the image AI-generated "
             f"and {n_models - votes_ai} judged it authentic.")

    if inconclusive:
        return (f"{basis} {tally} The combined signal was not strong or consistent "
                f"enough to support a classification. Treat this image as unresolved "
                f"and seek corroborating evidence before relying on it.")

    strength = "strong" if confidence >= 0.90 else "moderate"
    if label == C.LABEL_AI:
        body = (f"The detector found a {strength} match to statistical patterns "
                f"characteristic of images produced by diffusion-based generators. "
                f"Such patterns typically arise from the way these models synthesise "
                f"fine texture and edges.")
    else:
        body = (f"The detector found a {strength} match to patterns characteristic "
                f"of photographic capture, such as sensor noise and optical "
                f"characteristics that current generators reproduce imperfectly.")

    caveat = ""
    body = f"{tally} {body}"
    if quality < 0.55:
        caveat = (" Because image detail is limited, treat this result with more "
                  "caution than the confidence figure alone suggests.")
    return f"{basis} {body}{caveat}"


# --- Design Report 5.1 + 5.2: main entry point ---------------------------

def analyze(raw: bytes, filename: str) -> Result:
    """Full pipeline: validate, gate on quality, classify, build result."""
    started = time.perf_counter()
    img = validate_and_open(raw, filename)
    quality, quality_note = check_image_quality(img)

    if quality < C.MIN_IMAGE_QUALITY:
        return Result(
            label=C.LABEL_INCONCLUSIVE, confidence=None,
            explanation=build_explanation(C.LABEL_INCONCLUSIVE, 0.0, quality, True),
            quality_note=quality_note, quality_score=round(quality, 3),
            inconclusive=True, raw_scores={},
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            width=img.width, height=img.height,
        )

    try:
        pipes = get_pipeline()
    except Exception as e:
        # Model/device fault: a server problem, not the user's file.
        raise AnalysisError(f"Detection models unavailable: {e}")

    per_model = {}
    unreadable = []
    for mid, pipe in pipes.items():
        name = mid.split("/")[-1]
        # Requirement 3.2.5: enforce the wall-clock budget instead of assuming
        # it. Checked between members because the models run sequentially; a
        # single member cannot be pre-empted, but a slow ensemble is bounded.
        if time.perf_counter() - started > C.ANALYSIS_TIMEOUT:
            raise AnalysisError(
                f"Analysis exceeded the {C.ANALYSIS_TIMEOUT:.0f}s budget "
                f"after {len(per_model)} of {len(pipes)} models."
            )
        try:
            per_model[name] = round(_ai_score(pipe(img)), 4)
        except LabelFormatError:
            # Drop this member rather than let it vote "authentic" by accident.
            unreadable.append(name)
        except Exception as e:
            raise AnalysisError(f"Inference failed in {name}: {type(e).__name__}")

    # The calibration assumes the full ensemble; refuse rather than guess.
    if len(per_model) < C.MIN_ENSEMBLE_MEMBERS:
        raise AnalysisError(
            f"Only {len(per_model)} of {C.MIN_ENSEMBLE_MEMBERS} models produced "
            f"a usable score (unreadable labels: {unreadable or 'none'})."
        )

    values = list(per_model.values())

    # Weighted mean, not a plain average. Weights are keyed by model name
    # rather than position, so a change to ENSEMBLE_MODELS ordering cannot
    # silently reassign them. See config.ENSEMBLE_WEIGHTS for the measurement.
    # Unknown members default to weight 1 rather than raising: an unweighted
    # vote is a safe fallback, and a KeyError here would take down a request
    # over a configuration gap.
    weights = [C.ENSEMBLE_WEIGHTS.get(name, 1) for name in per_model]
    mean_ai = sum(w * v for w, v in zip(weights, values)) / sum(weights)

    spread = max(values) - min(values)

    votes_ai = sum(1 for v in values if v >= C.AI_DECISION_THRESHOLD)
    agreement = max(votes_ai, len(values) - votes_ai) / len(values)

    predicts_ai = mean_ai >= C.AI_DECISION_THRESHOLD
    top_label = C.LABEL_AI if predicts_ai else C.LABEL_REAL

    # Confidence is the distance from the decision boundary, scaled to 0-1.
    #
    # It is deliberately NOT damped by ensemble agreement. Measurement on the
    # project corpus showed agreement does not predict correctness (2-2 splits
    # were 100% accurate, n=7; 3-1 splits 76%, n=17), and that damping made the
    # confidence gate mathematically unreachable for evenly-split images. See
    # the calibration note in config.py. Agreement is still computed and
    # returned as diagnostic evidence for the user.
    if predicts_ai:
        margin = (mean_ai - C.AI_DECISION_THRESHOLD) / max(1e-6, 1.0 - C.AI_DECISION_THRESHOLD)
    else:
        margin = (C.AI_DECISION_THRESHOLD - mean_ai) / max(1e-6, C.AI_DECISION_THRESHOLD)
    confidence = max(0.0, min(1.0, 0.5 + 0.5 * margin))

    # Abstain when the raw score sits inside the band around the threshold,
    # i.e. the evidence is genuinely balanced.
    #
    # This is the ONLY abstention rule at this stage (the quality gate above is
    # the other). Two earlier gates were removed after measurement showed both
    # were unreachable by construction rather than by evidence:
    #   * a confidence floor: `confidence` is 0.5 + 0.5*margin, and `margin` is
    #     an absolute distance, so confidence is always >= 0.50. A test of
    #     `confidence < 0.50` could never be true, and the branch reporting
    #     "below the required threshold" could never execute.
    #   * a model-spread gate: `spread` is bounded by 1.0 while the configured
    #     limit was 1.01, so it could never fire either.
    # Both are documented in docs/STRESS_FINDINGS.md. Keeping dead predicates
    # (and the user-facing messages they guarded) would misrepresent how the
    # decision is actually made, so they are gone rather than merely disabled.
    near_boundary = abs(mean_ai - C.AI_DECISION_THRESHOLD) < C.DECISION_MARGIN_BAND
    inconclusive = near_boundary
    label = C.LABEL_INCONCLUSIVE if inconclusive else top_label

    if inconclusive:
        quality_note += (f" The combined score ({mean_ai:.2f}) sits within "
                         f"{C.DECISION_MARGIN_BAND:.2f} of the decision "
                         f"threshold, which is too close to call. No "
                         f"classification is reported.")

    return Result(
        label=label,
        confidence=round(confidence, 4),
        explanation=build_explanation(top_label, confidence, quality, inconclusive,
                                      votes_ai, len(values)),
        quality_note=quality_note, quality_score=round(quality, 3),
        inconclusive=inconclusive,
        raw_scores={"mean_ai_score": round(mean_ai, 4),
                    "model_agreement": round(agreement, 3),
                    "models_used": len(per_model),
                    "per_model": per_model},
        elapsed_ms=int((time.perf_counter() - started) * 1000),
        width=img.width, height=img.height,
    )
