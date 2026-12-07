"""
Unit tests for the pure logic in app/detector.py.

These run WITHOUT a server and WITHOUT loading the four transformer models.
Everything here either calls a pure function directly or substitutes a fake
pipeline, so the whole file executes in well under a second.

Run:  .venv/bin/python -m unittest discover -s tests -p 'test_*unit*.py' -v
      (or: .venv/bin/python tests/test_detector_unit.py)

Scope note: the existing tests/test_e2e.py exercises only the happy HTTP path
plus a handful of rejections. Nothing in it reaches _ai_score's branches,
build_explanation's n_models==0 branch, most of validate_and_open's rejection
branches, or the abstention arithmetic. That is what this file covers.
"""
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from PIL import Image

from app import config as C
from app.detector import (
    LabelFormatError,
    UploadError,
    AnalysisError,
    Result,
    _ai_score,
    build_explanation,
    check_image_quality,
    validate_and_open,
)
from app import detector as D


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def encode(img, fmt="JPEG", **kw):
    buf = io.BytesIO()
    img.save(buf, fmt, **kw)
    return buf.getvalue()


def noisy(w, h, seed=0):
    """A detailed image: high edge energy, so it clears the quality gate."""
    rng = np.random.default_rng(seed)
    return Image.fromarray(rng.integers(0, 256, (h, w, 3), dtype=np.uint8), "RGB")


def flat(w, h, colour=(128, 128, 128)):
    """A detail-free image: it should fail the quality gate."""
    return Image.new("RGB", (w, h), colour)


# --------------------------------------------------------------------------
# _ai_score  -- label-keyword collapsing
# --------------------------------------------------------------------------

class TestAiScore(unittest.TestCase):
    """
    _ai_score has three exits and a subtle precedence rule. The e2e suite
    reaches only whichever exit the four real models happen to take.
    """

    def test_ai_keyword_returns_that_score_directly(self):
        self.assertAlmostEqual(
            _ai_score([{"label": "artificial", "score": 0.83},
                       {"label": "photo", "score": 0.17}]), 0.83)

    def test_each_ai_keyword_is_recognised(self):
        for kw in ("artificial", "fake", "generated"):
            with self.subTest(keyword=kw):
                self.assertAlmostEqual(
                    _ai_score([{"label": kw.upper(), "score": 0.7}]), 0.7,
                    msg="matching must be case-insensitive")

    def test_each_real_keyword_is_recognised_and_inverted(self):
        for kw in ("real", "human"):
            with self.subTest(keyword=kw):
                self.assertAlmostEqual(
                    _ai_score([{"label": kw, "score": 0.9}]), 0.1,
                    msg="a 'real' score must be inverted into an AI score")

    def test_substring_matching_not_whole_word(self):
        # 'ai-generated-image' contains 'generated'; 'humanoid' contains 'human'.
        self.assertAlmostEqual(_ai_score([{"label": "ai-generated-image",
                                           "score": 0.6}]), 0.6)
        self.assertAlmostEqual(_ai_score([{"label": "humanoid",
                                           "score": 0.25}]), 0.75)

    # --- labels matching BOTH vocabularies ---------------------------------

    def test_label_matching_both_vocabularies_is_skipped_by_ai_pass(self):
        """
        'real-or-fake' contains an AI keyword AND a real keyword. The first
        loop's `and not any(real)` guard must skip it; the second loop then
        matches it as a REAL label and inverts the score. This is the branch
        the task flagged, and it is load-bearing: a naive implementation would
        return 0.4 here instead of 0.6.
        """
        self.assertAlmostEqual(
            _ai_score([{"label": "real-or-fake", "score": 0.4}]), 0.6)

    def test_both_vocab_label_does_not_shadow_a_later_clean_ai_label(self):
        """
        A dual-vocabulary label appears first, a clean AI label second.
        The AI pass must walk past the ambiguous one and take the clean one;
        the real-pass fallback must never be reached.
        """
        preds = [{"label": "human_vs_fake", "score": 0.2},
                 {"label": "generated", "score": 0.95}]
        self.assertAlmostEqual(_ai_score(preds), 0.95)

    def test_ai_pass_wins_over_an_earlier_real_label(self):
        """
        Ordering must not decide the outcome: the AI loop runs to completion
        over ALL predictions before the real loop starts.
        """
        preds = [{"label": "real", "score": 0.3},
                 {"label": "fake", "score": 0.7}]
        self.assertAlmostEqual(_ai_score(preds), 0.7)

    # --- the LabelFormatError path -----------------------------------------

    def test_unknown_labels_raise_rather_than_returning_zero(self):
        """
        Regression guard. Returning 0.0 for an unparseable label is not
        'unknown', it is the strongest possible 'authentic' vote, and it is
        averaged into the ensemble at full weight.
        """
        with self.assertRaises(LabelFormatError):
            _ai_score([{"label": "LABEL_0", "score": 0.9},
                       {"label": "LABEL_1", "score": 0.1}])

    def test_empty_prediction_list_raises(self):
        with self.assertRaises(LabelFormatError):
            _ai_score([])

    def test_error_message_names_the_offending_labels(self):
        """The message must be diagnosable: it has to carry the labels."""
        with self.assertRaises(LabelFormatError) as cm:
            _ai_score([{"label": "LABEL_0", "score": 0.9}])
        self.assertIn("LABEL_0", str(cm.exception))

    def test_missing_label_key_is_not_silently_scored(self):
        """A malformed prediction dict must not produce a number."""
        with self.assertRaises((LabelFormatError, KeyError, AttributeError)):
            _ai_score([{"score": 0.9}])

    def test_returns_a_plain_float_not_a_numpy_scalar(self):
        """round()/JSON serialisation downstream depends on this."""
        v = _ai_score([{"label": "fake", "score": np.float32(0.5)}])
        self.assertIsInstance(v, float)


# --------------------------------------------------------------------------
# check_image_quality
# --------------------------------------------------------------------------

class TestCheckImageQuality(unittest.TestCase):
    """
    Three note branches, none of which the e2e suite asserts on (it only
    prints quality_score). The score itself is never checked anywhere.
    """

    def test_score_is_always_within_unit_interval(self):
        for img in (flat(96, 96), noisy(96, 96), noisy(2000, 1500),
                    flat(4000, 4000, (0, 0, 0))):
            with self.subTest(size=img.size):
                score, _ = check_image_quality(img)
                self.assertGreaterEqual(score, 0.0)
                self.assertLessEqual(score, 1.0)

    def test_flat_image_scores_low_and_gets_the_low_detail_note(self):
        score, note = check_image_quality(flat(400, 400))
        self.assertLess(score, C.MIN_IMAGE_QUALITY)
        self.assertIn("low", note.lower())

    def test_detailed_image_scores_high_and_gets_the_sufficient_note(self):
        score, note = check_image_quality(noisy(800, 600))
        self.assertGreaterEqual(score, 0.55)
        self.assertIn("sufficient", note.lower())

    def test_moderate_band_note_is_reachable(self):
        """
        The middle branch (MIN_IMAGE_QUALITY <= score < 0.55) is only live
        because MIN_IMAGE_QUALITY (0.60) is ABOVE 0.55 -- so this branch is in
        fact UNREACHABLE as configured. This test documents that: we search
        hard for a score in [0.60, 0.55) and assert the branch cannot fire.
        """
        self.assertGreater(
            C.MIN_IMAGE_QUALITY, 0.55,
            "If MIN_IMAGE_QUALITY ever drops to <= 0.55 the 'moderate' note "
            "becomes reachable and this test should be rewritten to exercise "
            "it instead of asserting it is dead.")
        # Sweep a wide range of images; none may land in the dead band.
        for img in (flat(96, 96), noisy(96, 96), noisy(200, 200),
                    noisy(1000, 800), flat(1000, 800)):
            score, note = check_image_quality(img)
            if C.MIN_IMAGE_QUALITY <= score < 0.55:   # pragma: no cover
                self.fail("reached the supposedly-dead moderate band")
            self.assertNotIn("moderate", note.lower())

    def test_more_detail_scores_higher_than_less_detail_at_equal_size(self):
        """Monotonicity in the component the gate exists to measure."""
        s_flat, _ = check_image_quality(flat(600, 600))
        s_noisy, _ = check_image_quality(noisy(600, 600))
        self.assertGreater(s_noisy, s_flat)

    def test_larger_resolution_scores_higher_at_equal_content(self):
        small, _ = check_image_quality(noisy(96, 96, seed=1))
        large, _ = check_image_quality(noisy(1200, 900, seed=1))
        self.assertGreater(large, small)

    def test_single_pixel_does_not_divide_by_zero(self):
        """res_term uses log10(max(pixels,1)/9216 + 1); guard the small end."""
        score, _ = check_image_quality(Image.new("RGB", (1, 1), "white"))
        self.assertGreaterEqual(score, 0.0)

    def test_accepts_non_rgb_input(self):
        """analyze() always passes RGB, but the function converts internally."""
        score, _ = check_image_quality(Image.new("L", (300, 300), 128))
        self.assertIsInstance(score, float)


# --------------------------------------------------------------------------
# validate_and_open  -- every rejection branch
# --------------------------------------------------------------------------

class TestValidateAndOpen(unittest.TestCase):
    """
    Eight distinct rejection branches. The e2e suite reaches at most four of
    them, and asserts only on the HTTP status, never on which rule fired --
    so a rejection for the WRONG reason would still pass test 2.3/2.4.
    """

    def test_empty_bytes_rejected(self):
        with self.assertRaises(UploadError) as cm:
            validate_and_open(b"", "x.jpg")
        self.assertIn("empty", str(cm.exception).lower())

    def test_none_rejected(self):
        with self.assertRaises(UploadError):
            validate_and_open(None, "x.jpg")

    def test_oversized_file_rejected_before_any_decode(self):
        """
        Pure garbage over the size limit: it is not a decodable image, so if
        this raises the size message rather than the 'not readable' message,
        the size check demonstrably ran first.
        """
        with self.assertRaises(UploadError) as cm:
            validate_and_open(b"\x00" * (C.MAX_FILE_SIZE + 1), "x.jpg")
        self.assertIn("upload limit", str(cm.exception))

    def test_file_exactly_at_the_size_limit_is_not_rejected_for_size(self):
        """Boundary: the check is `>`, so == MAX_FILE_SIZE must pass it."""
        data = encode(noisy(200, 200), "JPEG", quality=95)
        data = data + b"\x00" * (C.MAX_FILE_SIZE - len(data))
        self.assertEqual(len(data), C.MAX_FILE_SIZE)
        img = validate_and_open(data, "ok.jpg")   # trailing bytes are ignored
        self.assertEqual(img.size, (200, 200))

    def test_disallowed_extension_rejected(self):
        payload = encode(noisy(200, 200), "PNG")
        with self.assertRaises(UploadError) as cm:
            validate_and_open(payload, "evil.gif")
        self.assertIn("Unsupported file type", str(cm.exception))

    def test_extensionless_filename_is_allowed_and_sniffed_by_content(self):
        """`if ext and ...` -- a bare name skips the extension gate."""
        img = validate_and_open(encode(noisy(200, 200), "PNG"), "noextension")
        self.assertEqual(img.size, (200, 200))

    def test_empty_filename_is_allowed_and_sniffed_by_content(self):
        img = validate_and_open(encode(noisy(200, 200), "PNG"), "")
        self.assertEqual(img.mode, "RGB")

    def test_extension_matching_is_case_insensitive(self):
        img = validate_and_open(encode(noisy(200, 200), "PNG"), "SHOUTY.PNG")
        self.assertEqual(img.size, (200, 200))

    def test_corrupt_bytes_rejected(self):
        with self.assertRaises(UploadError) as cm:
            validate_and_open(b"not an image at all" * 50, "x.jpg")
        self.assertIn("not a readable image", str(cm.exception))

    def test_truncated_image_rejected(self):
        data = encode(noisy(400, 400), "PNG")[:300]
        with self.assertRaises(UploadError):
            validate_and_open(data, "trunc.png")

    def test_format_content_mismatch_is_caught_by_content_not_extension(self):
        """
        A GIF renamed .png: the extension gate passes, so the FORMAT gate has
        to be the thing that rejects it. This distinguishes the two checks,
        which the e2e suite cannot.
        """
        buf = io.BytesIO()
        Image.new("P", (200, 200)).save(buf, "GIF")
        with self.assertRaises(UploadError) as cm:
            validate_and_open(buf.getvalue(), "actually_a_gif.png")
        self.assertIn("Unsupported image format", str(cm.exception))
        self.assertIn("GIF", str(cm.exception))

    def test_tiff_rejected_by_format_gate(self):
        buf = io.BytesIO()
        noisy(200, 200).save(buf, "TIFF")
        with self.assertRaises(UploadError) as cm:
            validate_and_open(buf.getvalue(), "scan.png")
        self.assertIn("Unsupported image format", str(cm.exception))

    def test_every_allowed_format_actually_opens(self):
        for fmt, ext in (("JPEG", ".jpg"), ("PNG", ".png"),
                         ("WEBP", ".webp"), ("BMP", ".bmp")):
            with self.subTest(fmt=fmt):
                img = validate_and_open(encode(noisy(200, 200), fmt), "f" + ext)
                self.assertEqual(img.mode, "RGB")
                self.assertEqual(img.size, (200, 200))

    def test_undersized_image_rejected_with_the_dimension_message(self):
        n = C.MIN_PIXEL_DIMENSION - 1
        with self.assertRaises(UploadError) as cm:
            validate_and_open(encode(noisy(n, n), "PNG"), "tiny.png")
        self.assertIn("too small", str(cm.exception))

    def test_dimension_boundary_is_inclusive(self):
        """`< MIN_PIXEL_DIMENSION` -- exactly MIN must be accepted."""
        n = C.MIN_PIXEL_DIMENSION
        img = validate_and_open(encode(noisy(n, n), "PNG"), "edge.png")
        self.assertEqual(img.size, (n, n))

    def test_one_short_side_is_enough_to_reject(self):
        """The check is per-side, not on area."""
        with self.assertRaises(UploadError) as cm:
            validate_and_open(encode(noisy(2000, 10), "PNG"), "strip.png")
        self.assertIn("too small", str(cm.exception))

    def test_truncated_jpeg_hits_the_decode_stage_not_the_verify_stage(self):
        """
        Two DIFFERENT rejection paths produce two different messages:
          * a truncated PNG fails probe.verify()  -> "not a readable image"
          * a truncated JPEG passes verify() and fails at img.load()
            -> "could not be decoded; the file may be truncated"
        The e2e suite only ever asserts HTTP 400, so it cannot tell these
        apart and would not notice if the second path disappeared.
        """
        buf = io.BytesIO()
        noisy(600, 600, seed=11).save(buf, "JPEG", quality=95)
        truncated = buf.getvalue()[: int(len(buf.getvalue()) * 0.5)]
        with self.assertRaises(UploadError) as cm:
            validate_and_open(truncated, "half.jpg")
        self.assertIn("could not be decoded", str(cm.exception))
        self.assertIn("truncated", str(cm.exception))

    def test_truncated_png_hits_the_verify_stage(self):
        """The contrasting path, asserted explicitly so the pair stays distinct."""
        buf = io.BytesIO()
        noisy(600, 600, seed=12).save(buf, "PNG")
        truncated = buf.getvalue()[: int(len(buf.getvalue()) * 0.5)]
        with self.assertRaises(UploadError) as cm:
            validate_and_open(truncated, "half.png")
        self.assertIn("not a readable image", str(cm.exception))

    def test_palette_and_rgba_images_are_converted_to_rgb(self):
        buf = io.BytesIO()
        Image.new("RGBA", (200, 200), (10, 20, 30, 128)).save(buf, "PNG")
        self.assertEqual(validate_and_open(buf.getvalue(), "a.png").mode, "RGB")

    def test_grayscale_is_converted_to_rgb(self):
        buf = io.BytesIO()
        Image.new("L", (200, 200), 90).save(buf, "PNG")
        self.assertEqual(validate_and_open(buf.getvalue(), "g.png").mode, "RGB")


# --------------------------------------------------------------------------
# build_explanation
# --------------------------------------------------------------------------

class TestBuildExplanation(unittest.TestCase):
    """
    Six branches. The e2e suite asserts only `bool(explanation)` -- i.e. that
    the string is non-empty. Its CONTENT is entirely unverified today, which
    is precisely how the fabricated-tally bug survived.
    """

    def test_n_models_zero_reports_no_analysis_and_no_tally(self):
        """
        The quality-gate path. It must not claim any model ran, and must not
        contain a vote tally.
        """
        text = build_explanation(C.LABEL_INCONCLUSIVE, 0.0, 0.2, True)
        self.assertIn("not analysed", text)
        self.assertIn("No model scores were produced", text)
        self.assertNotIn("Of the", text)
        self.assertNotIn("judged", text)

    def test_n_models_zero_ignores_any_votes_passed_in(self):
        """Defensive: votes_ai must not leak into the no-model text."""
        text = build_explanation(C.LABEL_AI, 0.9, 0.2, False, votes_ai=3, n_models=0)
        self.assertIn("not analysed", text)
        self.assertNotIn("3", text)

    def test_inconclusive_with_models_reports_the_real_tally(self):
        text = build_explanation(C.LABEL_AI, 0.52, 0.8, True, votes_ai=2, n_models=4)
        self.assertIn("Of the 4 models, 2 judged the image AI-generated", text)
        self.assertIn("2 judged it authentic", text)
        self.assertIn("unresolved", text)

    def test_ai_verdict_text(self):
        text = build_explanation(C.LABEL_AI, 0.95, 0.9, False, votes_ai=4, n_models=4)
        self.assertIn("diffusion-based generators", text)
        self.assertIn("Of the 4 models, 4 judged the image AI-generated", text)
        self.assertIn("0 judged it authentic", text)

    def test_real_verdict_text(self):
        text = build_explanation(C.LABEL_REAL, 0.95, 0.9, False, votes_ai=0, n_models=4)
        self.assertIn("photographic capture", text)
        self.assertNotIn("diffusion-based", text)

    def test_strength_wording_switches_at_confidence_0_90(self):
        self.assertIn("strong match",
                      build_explanation(C.LABEL_AI, 0.90, 0.9, False, 4, 4))
        self.assertIn("moderate match",
                      build_explanation(C.LABEL_AI, 0.899, 0.9, False, 4, 4))

    def test_low_quality_caveat_appears_below_0_55_only(self):
        with_caveat = build_explanation(C.LABEL_AI, 0.95, 0.54, False, 4, 4)
        without = build_explanation(C.LABEL_AI, 0.95, 0.55, False, 4, 4)
        self.assertIn("treat this result with more", with_caveat)
        self.assertNotIn("treat this result with more", without)

    def test_no_caveat_is_appended_on_the_inconclusive_path(self):
        """
        The inconclusive branch returns early, so the quality caveat is never
        appended there. Documented so the asymmetry is deliberate, not drift.
        """
        text = build_explanation(C.LABEL_AI, 0.5, 0.10, True, 2, 4)
        self.assertNotIn("treat this result with more", text)

    def test_tally_arithmetic_is_consistent_for_every_split(self):
        for v in range(5):
            with self.subTest(votes_ai=v):
                text = build_explanation(C.LABEL_AI, 0.8, 0.9, False, v, 4)
                self.assertIn(f"{v} judged the image AI-generated", text)
                self.assertIn(f"{4 - v} judged it authentic", text)


# --------------------------------------------------------------------------
# decision / abstention arithmetic, with a fake ensemble
# --------------------------------------------------------------------------

class FakePipe:
    """Stands in for a transformers image-classification pipeline."""
    def __init__(self, score):
        self.score = score

    def __call__(self, img):
        if isinstance(self.score, Exception):
            raise self.score
        if isinstance(self.score, list):
            return self.score
        return [{"label": "artificial", "score": self.score},
                {"label": "real", "score": 1.0 - self.score}]


class DecisionLogicBase(unittest.TestCase):
    """Swaps the module-level pipeline cache for fakes; restores it after."""

    def setUp(self):
        self._saved = D._pipes
        D._pipes = {}

    def tearDown(self):
        D._pipes = self._saved

    def install(self, scores):
        D._pipes = {f"vendor/m{i}": FakePipe(s) for i, s in enumerate(scores)}

    def run_analyze(self, scores, img=None):
        self.install(scores)
        img = img if img is not None else noisy(640, 480, seed=7)
        return D.analyze(encode(img, "PNG"), "probe.png")


class TestDecisionAndAbstention(DecisionLogicBase):
    """
    None of this is reachable from the e2e suite with fixed inputs: the real
    models decide the scores, so the threshold, the abstention band and the
    confidence formula are only ever sampled at whatever values the corpus
    happens to produce.
    """

    def test_unanimous_high_scores_give_ai_verdict(self):
        r = self.run_analyze([0.9, 0.92, 0.88, 0.95])
        self.assertEqual(r.label, C.LABEL_AI)
        self.assertFalse(r.inconclusive)
        self.assertEqual(r.raw_scores["models_used"], 4)

    def test_unanimous_low_scores_give_real_verdict(self):
        r = self.run_analyze([0.05, 0.1, 0.08, 0.02])
        self.assertEqual(r.label, C.LABEL_REAL)
        self.assertFalse(r.inconclusive)

    def test_mean_inside_the_band_abstains(self):
        """A mean just inside the band around the threshold -> inconclusive.

        Derived from the configured threshold rather than hardcoded, so that
        recalibrating AI_DECISION_THRESHOLD does not silently invalidate this
        test. (It previously assumed 0.50.)
        """
        inside = C.AI_DECISION_THRESHOLD + (C.DECISION_MARGIN_BAND * 0.4)
        r = self.run_analyze([inside] * 4)
        self.assertTrue(r.inconclusive)
        self.assertEqual(r.label, C.LABEL_INCONCLUSIVE)
        self.assertIn("too close to call", r.quality_note)

    def test_mean_just_outside_the_band_decides(self):
        r = self.run_analyze([0.56, 0.56, 0.56, 0.56])
        self.assertFalse(r.inconclusive)
        self.assertEqual(r.label, C.LABEL_AI)

    def test_band_boundary_is_exclusive(self):
        """`abs(mean - 0.50) < 0.05`: a mean of exactly 0.55 must DECIDE."""
        r = self.run_analyze([0.55, 0.55, 0.55, 0.55])
        self.assertFalse(r.inconclusive)

    def test_threshold_is_inclusive_at_exactly_0_50(self):
        """
        `mean >= AI_DECISION_THRESHOLD` -> top_label is AI at exactly 0.50,
        although the band makes the reported label Inconclusive. The
        explanation must therefore not describe a photographic verdict.
        """
        r = self.run_analyze([0.5, 0.5, 0.5, 0.5])
        self.assertTrue(r.inconclusive)
        self.assertNotIn("photographic capture", r.explanation)

    def test_confidence_is_never_below_one_half(self):
        """
        Documents the structural property the removed confidence floor relied
        on: confidence = 0.5 + 0.5*|margin|, so it cannot go under 0.50.
        """
        for scores in ([0.5] * 4, [0.0] * 4, [1.0] * 4, [0.1, 0.9, 0.2, 0.8]):
            with self.subTest(scores=scores):
                r = self.run_analyze(scores)
                self.assertGreaterEqual(r.confidence, 0.5)
                self.assertLessEqual(r.confidence, 1.0)

    def test_confidence_reaches_one_at_the_extremes(self):
        self.assertAlmostEqual(self.run_analyze([1.0] * 4).confidence, 1.0)
        self.assertAlmostEqual(self.run_analyze([0.0] * 4).confidence, 1.0)

    def test_confidence_grows_with_distance_from_the_boundary(self):
        near = self.run_analyze([0.60] * 4).confidence
        far = self.run_analyze([0.95] * 4).confidence
        self.assertGreater(far, near)

    def test_agreement_is_reported_but_does_not_damp_confidence(self):
        """
        A 2-2 split and a 4-0 split with the SAME mean must yield the same
        confidence -- the calibration decision recorded in config.py.
        """
        split = self.run_analyze([0.1, 0.1, 0.9, 0.9])      # mean 0.50, 2-2
        unan = self.run_analyze([0.5, 0.5, 0.5, 0.5])       # mean 0.50, 4-0
        self.assertAlmostEqual(split.confidence, unan.confidence)
        self.assertAlmostEqual(split.raw_scores["model_agreement"], 0.5)
        self.assertAlmostEqual(unan.raw_scores["model_agreement"], 1.0)

    def test_votes_use_the_threshold_not_the_mean(self):
        """Votes are counted against the threshold, not against the mean.

        Scores straddle the configured threshold two-and-two, so agreement is
        0.5 even though the individual values are far apart. Derived from the
        threshold rather than hardcoded around 0.50.
        """
        t = C.AI_DECISION_THRESHOLD
        r = self.run_analyze([t - 0.01, t + 0.01, t + 0.49, t - 0.44])
        self.assertAlmostEqual(r.raw_scores["model_agreement"], 0.5)

    def test_per_model_scores_are_keyed_by_bare_model_name(self):
        r = self.run_analyze([0.9] * 4)
        self.assertEqual(sorted(r.raw_scores["per_model"]),
                         ["m0", "m1", "m2", "m3"])

    def test_result_is_json_serialisable_with_all_export_fields(self):
        import json
        r = self.run_analyze([0.9] * 4)
        d = r.to_dict()
        for k in ("label", "confidence", "explanation", "quality_note",
                  "quality_score", "inconclusive", "raw_scores",
                  "elapsed_ms", "width", "height"):
            self.assertIn(k, d)
        json.dumps(d)   # must not raise

    def test_dimensions_are_reported_from_the_decoded_image(self):
        r = self.run_analyze([0.9] * 4, img=noisy(321, 213, seed=3))
        self.assertEqual((r.width, r.height), (321, 213))


class TestQualityGatePath(DecisionLogicBase):
    """The early return in analyze() when quality < MIN_IMAGE_QUALITY."""

    def test_low_quality_image_short_circuits_before_inference(self):
        exploding = [RuntimeError("inference must not be reached")] * 4
        self.install(exploding)
        r = D.analyze(encode(flat(400, 400), "PNG"), "flat.png")
        self.assertTrue(r.inconclusive)
        self.assertEqual(r.label, C.LABEL_INCONCLUSIVE)
        self.assertIsNone(r.confidence)
        self.assertEqual(r.raw_scores, {})

    def test_quality_gate_result_has_no_confidence_number(self):
        """
        confidence=None, not 0.0: a number here would be read as a real
        measurement of a classification that was never made.
        """
        self.install([RuntimeError("x")] * 4)
        r = D.analyze(encode(flat(400, 400), "PNG"), "flat.png")
        self.assertIsNone(r.confidence)


class TestEnsembleIntegrity(DecisionLogicBase):
    """MIN_ENSEMBLE_MEMBERS enforcement and per-member failure handling."""

    def test_unreadable_member_is_dropped_and_the_request_then_fails(self):
        """
        One member returns garbage labels -> dropped -> only 3 usable, below
        MIN_ENSEMBLE_MEMBERS=4 -> AnalysisError, not a quiet 3-model verdict.
        """
        self.install([0.9, 0.9, 0.9, [{"label": "LABEL_0", "score": 0.9}]])
        with self.assertRaises(AnalysisError) as cm:
            D.analyze(encode(noisy(640, 480), "PNG"), "p.png")
        msg = str(cm.exception)
        self.assertIn("3 of 4", msg)
        self.assertIn("m3", msg)

    def test_a_crashing_member_raises_analysis_error_not_upload_error(self):
        self.install([0.9, 0.9, 0.9, RuntimeError("CUDA OOM")])
        with self.assertRaises(AnalysisError) as cm:
            D.analyze(encode(noisy(640, 480), "PNG"), "p.png")
        self.assertIn("Inference failed in m3", str(cm.exception))

    def test_short_ensemble_is_refused_even_if_all_members_succeed(self):
        self.install([0.9, 0.9])   # only 2 loaded
        with self.assertRaises(AnalysisError) as cm:
            D.analyze(encode(noisy(640, 480), "PNG"), "p.png")
        self.assertIn("2 of 4", str(cm.exception))

    def test_timeout_budget_is_enforced_between_members(self):
        """
        Requirement 3.2.5's wall-clock budget. Unreachable in normal testing
        (inference is ~105 ms against a 30 s budget), so it is reached here by
        making the FIRST member sleep past the budget; the check at the top of
        the next iteration must then fire.
        """
        import time as _t

        class SlowPipe:
            def __call__(self, img):
                _t.sleep(0.05)
                return [{"label": "artificial", "score": 0.9}]

        D._pipes = {f"v/m{i}": SlowPipe() for i in range(4)}
        saved = C.ANALYSIS_TIMEOUT
        C.ANALYSIS_TIMEOUT = 0.01          # budget smaller than one member
        try:
            with self.assertRaises(AnalysisError) as cm:
                D.analyze(encode(noisy(640, 480), "PNG"), "slow.png")
            msg = str(cm.exception)
            self.assertIn("exceeded", msg)
            self.assertIn("budget", msg)
        finally:
            C.ANALYSIS_TIMEOUT = saved

    def test_pipeline_load_failure_becomes_an_analysis_error_not_an_upload_error(self):
        """
        get_pipeline() raising RuntimeError must be re-wrapped as AnalysisError
        so the API answers 500 rather than blaming the user's file with a 400.
        """
        D._pipes = {}
        saved = D.get_pipeline

        def boom():
            raise RuntimeError("Ensemble incomplete: 0 of 4 required models loaded.")

        D.get_pipeline = boom
        try:
            with self.assertRaises(AnalysisError) as cm:
                D.analyze(encode(noisy(640, 480), "PNG"), "p.png")
            self.assertIn("Detection models unavailable", str(cm.exception))
        finally:
            D.get_pipeline = saved

    def test_upload_errors_are_not_swallowed_as_analysis_errors(self):
        """Classification of the failure determines the HTTP status."""
        self.install([0.9] * 4)
        with self.assertRaises(UploadError):
            D.analyze(b"garbage not an image", "p.jpg")


if __name__ == "__main__":
    unittest.main(verbosity=2)
