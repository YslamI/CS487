"""
FastAPI application. Serves the single-page UI and the analysis endpoint.

Requirements covered: 3.1.1 upload, 3.1.2 classify, 3.1.3 result,
3.1.4 confidence, 3.1.5 explanation, 3.1.6 image+result, 3.1.7 errors,
3.1.8 analyse another, 3.1.9 AI label, 3.1.10 export.
"""
from pathlib import Path

from fastapi import FastAPI, File, UploadFile
from fastapi.responses import JSONResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from . import config as C
from .detector import analyze, UploadError, AnalysisError, get_pipeline

BASE = Path(__file__).resolve().parent
app = FastAPI(title="Veritas AI Image Detector", version="1.0")


@app.on_event("startup")
def warm():
    """
    Load the ensemble at startup so the first user request is not slow.

    A failure here is NOT swallowed: an incomplete ensemble produces
    miscalibrated verdicts (measured: 19.4% of verdicts flip, 11.1% become
    wrong when one member is missing), so it must be visible in the log and
    reflected by /api/health rather than hidden.
    """
    try:
        get_pipeline()
    except Exception as e:
        # Surface it; /api/health will report status "degraded".
        print(f"[startup] ensemble failed to load: {e}", flush=True)


@app.get("/api/health")
def health():
    """
    Reports the ensemble ACTUALLY loaded, not the configured wish-list.
    Previously this returned len(C.ENSEMBLE_MODELS) unconditionally, so a
    silently-degraded ensemble still advertised full strength.
    """
    try:
        loaded = sorted(get_pipeline().keys())
        err = None
    except Exception as e:
        loaded, err = [], str(e)

    ok = len(loaded) >= C.MIN_ENSEMBLE_MEMBERS
    body = {
        "status": "ok" if ok else "degraded",
        "models": C.ENSEMBLE_MODELS,
        "models_loaded": loaded,
        "ensemble_size": len(loaded),
        "ensemble_size_configured": len(C.ENSEMBLE_MODELS),
        "min_ensemble_members": C.MIN_ENSEMBLE_MEMBERS,
        "ai_decision_threshold": C.AI_DECISION_THRESHOLD,
        "decision_margin_band": C.DECISION_MARGIN_BAND,
        "min_quality": C.MIN_IMAGE_QUALITY,
        "max_file_mb": C.MAX_FILE_SIZE // (1024 * 1024),
    }
    if err:
        body["error"] = err
    return JSONResponse(body, status_code=200 if ok else 503)


@app.get("/api/metrics")
def metrics():
    """
    Requirement 3.2.1: the application "should report its accuracy, false
    positive and false negative rates." Previously these existed only in
    source comments and developer docs, i.e. nowhere a user could see them.
    Served here and rendered in the UI alongside every result.
    """
    return C.MEASURED


@app.post("/api/analyze")
def api_analyze(file: UploadFile = File(...)):
    """
    Design Report 5.1. The uploaded bytes live only for this request.

    Declared `def`, not `async def`, deliberately. `analyze()` is synchronous
    CPU/GPU work; running it in an async handler executes it ON the event loop
    and stalls every other client. Measured before this change: /api/health
    latency rose from 0.5 ms to 838 ms while one large analysis was in flight,
    and three concurrent analyses serialised completely. FastAPI runs a plain
    `def` handler in a threadpool, so requests no longer block each other.
    """
    raw = b""
    try:
        raw = file.file.read()
        result = analyze(raw, file.filename or "")
        return JSONResponse(result.to_dict())
    except UploadError as e:
        # The user's file was the problem -> 400.
        return JSONResponse({"error": str(e)}, status_code=400)
    except AnalysisError as e:
        # OUR problem, not theirs. Previously this was reported as 400, which
        # told the user to "choose a different file" for a server-side fault.
        print(f"[analyze] server-side failure: {e}", flush=True)
        return JSONResponse(
            {"error": "Analysis could not be completed due to a problem on the "
                      "server. Your file was not the cause. Please try again."},
            status_code=500,
        )
    except Exception as e:
        print(f"[analyze] unexpected {type(e).__name__}: {e}", flush=True)
        return JSONResponse(
            {"error": "Analysis did not finish. Please try again."}, status_code=500
        )
    finally:
        del raw  # FINALLY block of AnalyzeImage: drop the buffer


@app.get("/", response_class=HTMLResponse)
def index():
    return (BASE / "static" / "index.html").read_text(encoding="utf-8")


app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
