"""Does TTA stop the rotation/flip false positives? Attack each real photo."""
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
CORP=_require(_os.environ.get("VERITAS_ORIG", _os.path.join(_REPO,"docs","original_corpus")),
              "Original 50-file corpus", "VERITAS_ORIG")
ORI=(None,Image.FLIP_LEFT_RIGHT,Image.ROTATE_180,Image.FLIP_TOP_BOTTOM)

def ens(im):
    v=[D._ai_score(p(im)) for p in D._pipes.values()]
    return sum(v)/len(v)
def tta_scores(img):
    return [ens(img if t is None else img.transpose(t)) for t in ORI]
def verdict(m):
    if abs(m-0.5)<C.DECISION_MARGIN_BAND: return 'Inconclusive'
    return 'AI' if m>=0.5 else 'Real'

ATT={'rot180':Image.ROTATE_180,'flip_h':Image.FLIP_LEFT_RIGHT}
cur_fp=tta_fp=tta_sp_fp=0; tot=0
print(f"{'file':14s} {'attack':8s} {'current':>13s} {'TTA':>13s} {'TTA+spread':>13s}")
for f in sorted(os.listdir(os.path.join(CORP,'B'))):
    if not f.lower().endswith(('.jpg','.jpeg')): continue
    img0=Image.open(os.path.join(CORP,'B',f)).convert('RGB')
    q,_=D.check_image_quality(img0)
    if q<C.MIN_IMAGE_QUALITY: continue
    for an,at in ATT.items():
        adv=img0.transpose(at); tot+=1
        cur=verdict(ens(adv))
        s=tta_scores(adv); t=verdict(sum(s)/4)
        tsp='Inconclusive' if (max(s)-min(s))>0.30 else t
        if cur=='AI': cur_fp+=1
        if t=='AI': tta_fp+=1
        if tsp=='AI': tta_sp_fp+=1
        if cur=='AI' or t=='AI':
            print(f"{f:14s} {an:8s} {cur:>13s} {t:>13s} {tsp:>13s}")
print(f"\nattacked real photos: {tot} trials")
print(f"  FALSE POSITIVES  current={cur_fp}  TTA={tta_fp}  TTA+spread={tta_sp_fp}")
