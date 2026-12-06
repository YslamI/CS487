"""
Regression tests: one per defect already found and fixed in this prototype.

Each test exists so that a specific fix cannot be silently undone. The
docstrings record what the defect WAS and why the fix matters, because a bare
assertion does not explain itself to whoever breaks it next semester.

Two layers:
  * in-process tests -- always run; no server, no models.
  * HTTP tests        -- run only if a server is reachable; they verify the
                         status code and body the user actually sees.

Env:
  VERITAS_URL   base URL of a running server (default http://127.0.0.1:8777)
  Set VERITAS_SKIP_HTTP=1 to skip the HTTP layer outright.

Run:  .venv/bin/python -m unittest tests.test_regressions -v
"""
import inspect
import io
import json
import os
import sys
import unittest
from unittest import mock
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from PIL import Image

from app import config as C
from app import detector as D
from app import main as M
from app.detector import AnalysisError, LabelFormatError, UploadError, _ai_score

BASE = os.environ.get("VERITAS_URL", "http://127.0.0.1:8777")


def noisy(w, h, seed=0):
    rng = np.random.default_rng(seed)
    return Image.fromarray(rng.integers(0, 256, (h, w, 3), dtype=np.uint8), "RGB")


def encode(img, fmt="PNG", **kw):
    buf = io.BytesIO()
    img.save(buf, fmt, **kw)
    return buf.getvalue()


def post(path, filename, data, timeout=120):
    b = "----veritasregress"
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"{filename}\"\r\nContent-Type: application/octet-stream"
            f"\r\n\r\n").encode() + data + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(
        BASE + path, data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def server_is_up():
    if os.environ.get("VERITAS_SKIP_HTTP"):
        return False
    try:
        with urllib.request.urlopen(BASE + "/api/health", timeout=5) as r:
            return r.status in (200, 503)
    except Exception:
        return False


SERVER_UP = server_is_up()
requires_server = unittest.skipUnless(
    SERVER_UP, f"no Veritas server reachable at {BASE}")


class FakePipe:
    def __init__(self, score):
        self.score = score

    def __call__(self, img):
        if isinstance(self.score, Exception):
            raise self.score
        if isinstance(self.score, list):
            return self.score
        return [{"label": "artificial", "score": self.score},
                {"label": "real", "score": 1.0 - self.score}]


class FakeEnsembleMixin:
    def setUp(self):
        self._saved = D._pipes
        D._pipes = {}

    def tearDown(self):
        D._pipes = self._saved

    def install(self, scores):
        D._pipes = {f"vendor/m{i}": FakePipe(s) for i, s in enumerate(scores)}


# ==========================================================================
# REGRESSION 1 -- decompression bomb must be rejected BEFORE decode
# ==========================================================================

class TestDecompressionBombRegression(unittest.TestCase):
    """
    WAS: a 651 KB PNG decoded to 144 megapixels, drove RSS from 568 MB to
    over 4 GB, and still returned HTTP 200. Pillow's own 89 Mpx default only
    warns and decodes anyway.
    NOW: MAX_IMAGE_PIXELS (50 Mpx) is checked against the HEADER dimensions,
    before any pixel data is read.
    """

    @staticmethod
    def bomb(w, h):
        """A uniform PNG: tiny on disk, enormous once decoded."""
        return encode(Image.new("RGB", (w, h), (7, 7, 7)), "PNG")

    def test_sixty_megapixel_header_is_rejected(self):
        payload = self.bomb(10000, 6000)    # 60 Mpx
        with self.assertRaises(UploadError) as cm:
            D.validate_and_open(payload, "bomb.png")
        msg = str(cm.exception)
        self.assertIn("too large to analyse", msg)
        self.assertIn("60 megapixels", msg)

    def test_the_bomb_payload_is_genuinely_small_on_disk(self):
        """
        Guards the premise of the test: if this file were large, MAX_FILE_SIZE
        would reject it and the pixel gate would never be proven to work.
        """
        payload = self.bomb(10000, 6000)
        self.assertLess(len(payload), C.MAX_FILE_SIZE,
                        "payload must pass the byte-size gate to reach the "
                        "pixel gate")

    def test_rejection_happens_without_decoding_the_pixels(self):
        """
        The decisive property. We make Image.Image.load() -- the call that
        materialises pixel data -- explode. If validation still returns the
        pixel-count UploadError, nothing was decoded.
        """
        payload = self.bomb(10000, 6000)
        original = Image.Image.load

        def exploding_load(self_img, *a, **k):
            raise AssertionError("pixel data was decoded before the size gate")

        Image.Image.load = exploding_load
        try:
            with self.assertRaises(UploadError) as cm:
                D.validate_and_open(payload, "bomb.png")
            self.assertIn("megapixels", str(cm.exception))
        finally:
            Image.Image.load = original

    def test_just_under_the_limit_is_accepted(self):
        """The gate must not reject legitimate large photographs."""
        w, h = 7000, 7000                    # 49 Mpx, under 50 Mpx
        self.assertLess(w * h, C.MAX_IMAGE_PIXELS)
        img = D.validate_and_open(self.bomb(w, h), "big_but_ok.png")
        self.assertEqual(img.size, (w, h))

    def test_limit_is_configured_below_pillow_default_warning_point(self):
        self.assertLessEqual(C.MAX_IMAGE_PIXELS, 89_000_000)
        self.assertGreaterEqual(C.MAX_IMAGE_PIXELS, 20_000_000)

    def test_pillows_own_bomb_error_is_dead_code_at_this_configuration(self):
        """
        Documents WHY the two `except Image.DecompressionBombError` handlers in
        validate_and_open are never executed, rather than leaving them as
        mysterious uncovered lines.

        Pillow raises DecompressionBombError only above 2 * MAX_IMAGE_PIXELS
        (178.9 Mpx here). Our own gate rejects at 50 Mpx, so our check ALWAYS
        fires first and Pillow's error is unreachable. That is the correct
        ordering -- our limit is the stricter one -- but it means those two
        handlers are defensive dead code.

        If someone raises C.MAX_IMAGE_PIXELS above Pillow's trigger point,
        this test fails and tells them the handlers have just gone live.
        """
        pillow_trigger = (Image.MAX_IMAGE_PIXELS or 0) * 2
        self.assertLess(
            C.MAX_IMAGE_PIXELS, pillow_trigger,
            f"C.MAX_IMAGE_PIXELS ({C.MAX_IMAGE_PIXELS}) has risen above "
            f"Pillow's DecompressionBombError trigger ({pillow_trigger}). The "
            f"`except Image.DecompressionBombError` handlers in "
            f"validate_and_open are now reachable and need real tests.")

    @requires_server
    def test_sixty_megapixel_upload_returns_http_400(self):
        status, body = post("/api/analyze", "bomb.png", self.bomb(10000, 6000))
        self.assertEqual(status, 400, f"got {status}: {body}")
        self.assertIn("megapixels", body.get("error", ""))

    @requires_server
    def test_server_still_healthy_after_the_bomb(self):
        """A rejection must not have cost the server its ensemble."""
        post("/api/analyze", "bomb.png", self.bomb(10000, 6000))
        with urllib.request.urlopen(BASE + "/api/health", timeout=10) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(json.loads(r.read())["status"], "ok")


# ==========================================================================
# REGRESSION 2 -- quality-gate explanation must not claim a model ran
# ==========================================================================

class TestQualityGateExplanationRegression(FakeEnsembleMixin, unittest.TestCase):
    """
    WAS: the quality-gate early return called build_explanation with the
    default n_models=1, so the user was told "Of the 1 models, 0 judged the
    image AI-generated" for inference that NEVER RAN -- a fabricated
    measurement, the exact failure Design Report 5.2 forbids.
    NOW: n_models defaults to 0 and that branch returns a no-analysis text.
    """

    FLAT = None

    def setUp(self):
        super().setUp()
        self.FLAT = encode(Image.new("RGB", (400, 400), (128, 128, 128)), "PNG")

    def analyze_flat(self):
        # Any attempt to run inference raises, proving no model was consulted.
        self.install([RuntimeError("must not run")] * 4)
        return D.analyze(self.FLAT, "flat.png")

    def test_no_vote_tally_in_the_quality_gate_explanation(self):
        text = self.analyze_flat().explanation
        for forbidden in ("Of the", "judged", "models judged", "vote"):
            self.assertNotIn(forbidden, text,
                             f"explanation must not report a tally: {text!r}")

    def test_explanation_states_no_models_ran(self):
        text = self.analyze_flat().explanation
        self.assertIn("not analysed by the detection models", text)
        self.assertIn("No model scores were produced", text)

    def test_no_digits_at_all_in_the_quality_gate_explanation(self):
        """A number here would read as a measurement; there is none to report."""
        text = self.analyze_flat().explanation
        self.assertFalse(any(ch.isdigit() for ch in text),
                         f"no figure may appear: {text!r}")

    def test_raw_scores_are_empty_and_confidence_is_none(self):
        r = self.analyze_flat()
        self.assertEqual(r.raw_scores, {})
        self.assertIsNone(r.confidence)
        self.assertTrue(r.inconclusive)

    def test_default_n_models_is_zero_not_one(self):
        """The literal defect: the default used to be 1."""
        default = inspect.signature(D.build_explanation).parameters["n_models"].default
        self.assertEqual(default, 0,
                         "n_models must default to 0; a default of 1 makes the "
                         "no-model path invent a one-model tally")

    def test_analyze_does_not_pass_a_model_count_on_the_gate_path(self):
        """
        Belt and braces: even if the default changed, the call site must not
        supply a count. Verified behaviourally above; this pins the text.
        """
        text = D.build_explanation(C.LABEL_INCONCLUSIVE, 0.0, 0.2, True)
        self.assertEqual(text, self.analyze_flat().explanation)

    @requires_server
    def test_http_quality_gate_response_claims_no_models(self):
        status, body = post("/api/analyze", "flat.png", self.FLAT)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["inconclusive"])
        self.assertIsNone(body["confidence"])
        self.assertEqual(body["raw_scores"], {})
        self.assertIn("No model scores were produced", body["explanation"])
        self.assertNotIn("Of the", body["explanation"])


# ==========================================================================
# REGRESSION 3 -- unparseable labels must raise, never score 0.0
# ==========================================================================

class TestLabelFormatErrorRegression(FakeEnsembleMixin, unittest.TestCase):
    """
    WAS: _ai_score returned 0.0 when no label matched either vocabulary. 0.0
    is not "unknown" -- it is the strongest possible AUTHENTIC vote, averaged
    into the ensemble at full weight. Measured: one unparseable member dragged
    a unanimous 0.95 ensemble down to 0.71.
    NOW: LabelFormatError is raised, the member is dropped, and the short
    ensemble is then refused.
    """

    GARBAGE = [{"label": "LABEL_0", "score": 0.9},
               {"label": "LABEL_1", "score": 0.1}]

    def test_unknown_labels_raise(self):
        with self.assertRaises(LabelFormatError):
            _ai_score(self.GARBAGE)

    def test_unknown_labels_do_not_return_zero(self):
        """Phrased as the defect itself, so the diff that reintroduces it fails."""
        try:
            value = _ai_score(self.GARBAGE)
        except LabelFormatError:
            return
        self.fail(f"_ai_score returned {value!r} for unrecognised labels; it "
                  f"must raise LabelFormatError instead")

    def test_a_dropped_member_cannot_drag_the_ensemble_mean_down(self):
        """
        The measured symptom: three members at 0.95 plus one unparseable one.
        The old code produced a mean of ~0.71 and a 'Real/Authentic'-leaning
        result. The new code refuses outright rather than reporting a number
        built from a phantom vote.
        """
        self.install([0.95, 0.95, 0.95, self.GARBAGE])
        with self.assertRaises(AnalysisError) as cm:
            D.analyze(encode(noisy(640, 480), "PNG"), "p.png")
        self.assertIn("3 of 4", str(cm.exception))

    def test_dropped_member_is_named_in_the_failure(self):
        self.install([0.95, 0.95, 0.95, self.GARBAGE])
        with self.assertRaises(AnalysisError) as cm:
            D.analyze(encode(noisy(640, 480), "PNG"), "p.png")
        self.assertIn("m3", str(cm.exception))

    def test_a_label_matching_both_vocabularies_still_scores(self):
        """
        The fix must not over-trigger: 'real-or-fake' is parseable (it is a
        REAL label, because the AI pass excludes dual matches) and must NOT
        raise.
        """
        self.assertAlmostEqual(_ai_score([{"label": "real-or-fake",
                                           "score": 0.4}]), 0.6)


# ==========================================================================
# REGRESSION 4 -- server faults must be 500, not 400
# ==========================================================================

class TestServerFaultStatusRegression(unittest.TestCase):
    """
    WAS: an AnalysisError (model fault, OOM, device error) was reported as
    HTTP 400, telling the user to "choose a different file" for a fault their
    file did not cause.
    NOW: UploadError -> 400, AnalysisError -> 500 with a message that says so.
    """

    def _call_handler(self, exc):
        """Drive main.api_analyze with a stub upload whose analyze() raises."""
        class StubFile:
            filename = "p.png"

            class file:
                @staticmethod
                def read():
                    return b"xx"

        saved = M.analyze
        M.analyze = lambda raw, name: (_ for _ in ()).throw(exc)
        try:
            return M.api_analyze(StubFile())
        finally:
            M.analyze = saved

    def test_analysis_error_maps_to_500(self):
        resp = self._call_handler(AnalysisError("models unavailable"))
        self.assertEqual(resp.status_code, 500)

    def test_upload_error_still_maps_to_400(self):
        resp = self._call_handler(UploadError("The selected file is empty."))
        self.assertEqual(resp.status_code, 400)

    def test_unexpected_exception_maps_to_500(self):
        resp = self._call_handler(ZeroDivisionError("boom"))
        self.assertEqual(resp.status_code, 500)

    def test_500_body_does_not_blame_the_user_s_file(self):
        body = json.loads(self._call_handler(AnalysisError("x")).body)
        self.assertIn("Your file was not the cause", body["error"])

    def test_500_body_does_not_leak_internal_detail(self):
        """The user must not see the stack-level cause string."""
        body = json.loads(self._call_handler(
            AnalysisError("CUDA OOM at layer 7 of /Users/secret/path")).body)
        self.assertNotIn("CUDA", body["error"])
        self.assertNotIn("/Users/", body["error"])

    def test_400_body_carries_the_actionable_upload_message(self):
        body = json.loads(self._call_handler(
            UploadError("File exceeds the 15 MB upload limit.")).body)
        self.assertIn("15 MB upload limit", body["error"])


# ==========================================================================
# REGRESSION 5 -- analysis handler must stay off the event loop
# ==========================================================================

class TestSyncHandlerRegression(unittest.TestCase):
    """
    WAS: `async def api_analyze` ran synchronous CPU/GPU inference ON the
    event loop. Measured: /api/health latency rose from 0.5 ms to 838 ms while
    one analysis was in flight, and three concurrent analyses serialised.
    NOW: a plain `def` handler, which FastAPI runs in a threadpool.

    This is a structural assertion rather than a load test: a load test would
    be slow and flaky, while the property that matters is a one-keyword
    property of the source.
    """

    def test_api_analyze_is_not_a_coroutine_function(self):
        self.assertFalse(
            inspect.iscoroutinefunction(M.api_analyze),
            "api_analyze must be a plain `def`. Declared `async def`, the "
            "synchronous analyze() call blocks the event loop and stalls "
            "every other client.")

    def test_analyze_is_synchronous(self):
        self.assertFalse(inspect.iscoroutinefunction(D.analyze))


# ==========================================================================
# REGRESSION 6 -- the ensemble must never silently degrade
# ==========================================================================

class TestEnsembleIntegrityRegression(FakeEnsembleMixin, unittest.TestCase):
    """
    WAS: a partially-loaded ensemble served results anyway, and /api/health
    reported len(ENSEMBLE_MODELS) unconditionally, so a degraded service still
    advertised full strength. Measured: dropping one member flipped 19.4% of
    verdicts and made 11.1% outright wrong, including three real photographs
    newly labelled AI-Generated.
    NOW: MIN_ENSEMBLE_MEMBERS is enforced in get_pipeline() AND again in
    analyze(), and health reports the models actually loaded.
    """

    def test_min_members_equals_the_full_configured_ensemble(self):
        self.assertEqual(C.MIN_ENSEMBLE_MEMBERS, len(C.ENSEMBLE_MODELS))

    def test_analyze_refuses_a_three_member_ensemble(self):
        self.install([0.9, 0.9, 0.9])
        with self.assertRaises(AnalysisError) as cm:
            D.analyze(encode(noisy(640, 480), "PNG"), "p.png")
        self.assertIn("3 of 4", str(cm.exception))

    @staticmethod
    def _patch_pipeline(fn):
        """
        Patch the transformers factory that detector.get_pipeline() resolves.

        NOTE: `transformers` is a _LazyModule and `get_pipeline` does
        `from transformers import pipeline`, which resolves through the
        SUBMODULE binding (transformers.pipelines.pipeline), not the lazy
        module's __dict__. Patching only `transformers.pipeline` appears to
        work once and then silently stops working, because _LazyModule
        memoises the attribute via setattr on first access. Both names are
        therefore patched. Getting this wrong loads the four real models.
        """
        import transformers
        import transformers.pipelines as _p
        return (mock.patch.object(_p, "pipeline", fn),
                mock.patch.object(transformers, "pipeline", fn))

    def test_get_pipeline_clears_the_cache_when_loading_falls_short(self):
        """
        A half-populated _pipes dict must not be left behind: the next call
        would see a non-empty cache, skip loading, and serve a short ensemble.
        """
        D._pipes = {}
        calls = {"n": 0}

        def flaky(task, model=None, device=None, **kw):
            calls["n"] += 1
            if calls["n"] <= 2:
                return FakePipe(0.9)
            raise OSError("model not found")

        a, b = self._patch_pipeline(flaky)
        with a, b:
            with self.assertRaises(RuntimeError) as cm:
                D.get_pipeline()
            self.assertIn("Ensemble incomplete", str(cm.exception))
            self.assertEqual(D._pipes, {},
                             "a partial ensemble must not be cached")
        D._pipes = {}

    def test_failure_message_names_the_models_that_failed(self):
        D._pipes = {}

        def all_fail(task, model=None, device=None, **kw):
            raise OSError("no such model")

        a, b = self._patch_pipeline(all_fail)
        with a, b:
            with self.assertRaises(RuntimeError) as cm:
                D.get_pipeline()
            msg = str(cm.exception)
            self.assertIn("OSError", msg)
            self.assertIn("Refusing to serve miscalibrated results", msg)
            self.assertEqual(D._pipes, {})
        D._pipes = {}

    @requires_server
    def test_health_reports_the_models_actually_loaded(self):
        with urllib.request.urlopen(BASE + "/api/health", timeout=10) as r:
            body = json.loads(r.read())
        self.assertEqual(body["ensemble_size"], len(body["models_loaded"]),
                         "ensemble_size must count loaded models, not the "
                         "configured wish-list")
        self.assertEqual(body["status"],
                         "ok" if body["ensemble_size"] >= body["min_ensemble_members"]
                         else "degraded")


# ==========================================================================
# REGRESSION 7 -- privacy wording must match what the code does
# ==========================================================================

class TestPrivacyWordingRegression(unittest.TestCase):
    """
    WAS: user-facing text overstated the privacy guarantee.
    NOW: the claim must be limited to what the code can actually support --
    the upload buffer is dropped in a `finally`, nothing is written to disk.
    This test pins the two verifiable facts and flags absolute claims.
    """

    UI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "app", "static", "index.html")

    def test_handler_drops_the_upload_buffer_in_a_finally_block(self):
        src = inspect.getsource(M.api_analyze)
        self.assertIn("finally:", src)
        self.assertIn("del raw", src)

    def test_detector_never_opens_a_file_for_writing(self):
        src = inspect.getsource(D)
        for forbidden in ("open(", "\"wb\"", "'wb'", "savefig", ".save("):
            if forbidden == "open(":
                # Image.open / io.BytesIO are fine; a bare builtin open( is not.
                self.assertNotIn("\n    open(", src)
                self.assertNotIn("= open(", src)
            else:
                self.assertNotIn(forbidden, src,
                                 f"detector must not persist anything: {forbidden}")

    def test_starlette_spools_large_uploads_to_disk(self):
        """
        The FACT that made the original wording false, pinned so nobody
        restores an absolute claim.

        Starlette's multipart parser uses SpooledTemporaryFile with
        spool_max_size = 1 MiB. Any upload larger than that is written to a
        temporary FILE ON DISK before api_analyze ever runs -- so "never
        stored on the server" was untrue for most photographs. The honest
        claim is the narrower one: no copy is RETAINED past the request.
        """
        import starlette.formparsers as fp
        self.assertEqual(
            fp.MultiPartParser.spool_max_size, 1024 * 1024,
            "Starlette's spool threshold changed; the privacy wording in the "
            "UI/report was calibrated against 1 MiB and must be re-checked.")

    def test_ui_does_not_make_an_absolute_privacy_claim(self):
        """
        Honest note: the shipped UI currently contains NO privacy wording at
        all, so this check is presently vacuous. It is kept as a tripwire for
        the day someone adds a privacy blurb -- at which point an absolute
        claim would be caught. It is NOT evidence that the wording is correct.
        """
        if not os.path.exists(self.UI):
            self.skipTest("UI file not present")
        with open(self.UI, encoding="utf-8") as fh:
            text = fh.read().lower()
        for overclaim in ("never stored", "not stored anywhere",
                          "completely private", "100% private",
                          "guaranteed private", "never touches disk",
                          "never written to disk"):
            self.assertNotIn(
                overclaim, text,
                f"absolute privacy claim {overclaim!r} is not supportable: "
                f"Starlette spools uploads over 1 MiB to a temp file on disk.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
