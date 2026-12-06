import os, sys, os, json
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
def ens(im):
    v=[D._ai_score(p(im)) for p in D._pipes.values()]
    return sum(v)/len(v), v
out=[]
print("NORMALIZED corpus - per image")
for sub,gt in (('A','ai'),('B','real')):
    for f in sorted(os.listdir(os.path.join(NORM,sub))):
        if not f.lower().endswith(('.jpg','.jpeg')): continue
        im=Image.open(os.path.join(NORM,sub,f)).convert('RGB')
        q,_=D.check_image_quality(im)
        if q<C.MIN_IMAGE_QUALITY:
            print(f"  {f:14s} gt={gt:4s} GATED q={q:.3f}"); out.append((f,gt,None,q)); continue
        m,v=ens(im)
        lab='Inconclusive' if abs(m-0.5)<C.DECISION_MARGIN_BAND else ('AI' if m>=0.5 else 'Real')
        flag='' if (lab=='Inconclusive' or (lab=='AI')==(gt=='ai')) else '  <-- WRONG'
        print(f"  {f:14s} gt={gt:4s} mean={m:.3f} q={q:.3f} {lab}{flag}")
        out.append((f,gt,m,q))
json.dump(out,open(_os.path.join(NORM,"scores.json"),"w"),indent=1)
# AUC
ai=[m for f,g,m,q in out if g=='ai' and m is not None]
re_=[m for f,g,m,q in out if g=='real' and m is not None]
pairs=sum((a>r)+0.5*(a==r) for a in ai for r in re_)
print(f"\nAUC (normalized) = {pairs/(len(ai)*len(re_)):.3f}   n_ai={len(ai)} n_real={len(re_)}")
