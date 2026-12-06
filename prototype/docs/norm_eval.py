"""Decisive test: with the encoding confound removed, does detection survive?"""
import os, sys, os
import os as _os
_REPO = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
# Corpus roots are configurable so these scripts run on any machine. They
# previously hardcoded one developer's scratchpad and died with FileNotFoundError
# anywhere else, which made the documented reproduction command unusable.
#   VERITAS_NORM  - normalized corpus (defaults to the one shipped in docs/)
#   VERITAS_ORIG  - original 50-file corpus (not distributable; see SOURCES.md)
_NORM_DEFAULT = _os.path.join(_REPO, "docs", "normalized_corpus")

def _require(root, label, envvar):
    """Fail with an explanation rather than a bare FileNotFoundError."""
    if _os.path.isdir(root) and any(
            _os.path.isdir(_os.path.join(root, d)) for d in ("A", "B", "C", "D")):
        return root
    raise SystemExit(
        f"\n{label} not found at:\n  {root}\n\n"
        "This corpus is not committed to the repository. The authentic\n"
        "photographs came from Pexels, whose terms forbid redistributing their\n"
        "content standalone - including content altered only by resizing or\n"
        "cropping, which is exactly our normalisation.\n\n"
        "docs/normalized_corpus/SOURCES.md lists every photo ID and the exact\n"
        "normalisation recipe, so the corpus can be recreated. Then run:\n"
        f"  {envvar}=/path/to/corpus python docs/" + _os.path.basename(__file__) + "\n\n"
        "docs/normalized_corpus/scores.json holds the per-image ensemble scores\n"
        "behind the published figures, if you only want to check the arithmetic.")


sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image
from app import detector as D, config as C
D.get_pipeline()
NORM=_require(_os.environ.get("VERITAS_NORM", _NORM_DEFAULT),
              "Normalized corpus", "VERITAS_NORM")
ORIG=_require(_os.environ.get("VERITAS_ORIG", _os.path.join(_REPO,"docs","original_corpus")),
              "Original 50-file corpus", "VERITAS_ORIG")

def ens(im):
    v=[D._ai_score(p(im)) for p in D._pipes.values()]
    return sum(v)/len(v)

def run(root,tag):
    rows=[]
    for sub,gt in (('A','ai'),('B','real')):
        for f in sorted(os.listdir(os.path.join(root,sub))):
            if not f.lower().endswith(('.jpg','.jpeg')): continue
            im=Image.open(os.path.join(root,sub,f)).convert('RGB')
            q,_=D.check_image_quality(im)
            if q < C.MIN_IMAGE_QUALITY:
                rows.append((f,gt,None,q)); continue
            rows.append((f,gt,ens(im),q))
    tp=tn=fp=fn=inc=gate=0
    for f,gt,m,q in rows:
        if m is None: gate+=1; continue
        if abs(m-0.5)<C.DECISION_MARGIN_BAND: inc+=1; continue
        pred='ai' if m>=0.5 else 'real'
        if pred=='ai' and gt=='ai': tp+=1
        elif pred=='real' and gt=='real': tn+=1
        elif pred=='ai': fp+=1
        else: fn+=1
    n=tp+tn+fp+fn
    print(f"\n{tag}: decided={n}  acc={100*(tp+tn)/n if n else 0:.1f}%  TP={tp} TN={tn} FP={fp} FN={fn} inc={inc} gated={gate}")
    ai=[m for f,g,m,q in rows if g=='ai' and m is not None]
    re_=[m for f,g,m,q in rows if g=='real' and m is not None]
    if ai and re_:
        print(f"   AI  mean={sum(ai)/len(ai):.3f} range [{min(ai):.3f},{max(ai):.3f}]")
        print(f"   REAL mean={sum(re_)/len(re_):.3f} range [{min(re_):.3f},{max(re_):.3f}]")
        print(f"   separation gap (min_ai - max_real) = {min(ai)-max(re_):+.3f}")
    return rows

run(ORIG,"ORIGINAL (confounded: 768px/no-EXIF vs 1000px/EXIF)")
run(NORM,"NORMALIZED (both 640x640, q85, no EXIF)")
