"""For each image, drop each model in turn: does the VERDICT change?"""
import os, sys, os, csv, itertools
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
from app import detector as D, config as C
D.get_pipeline()
CORP=_require(_os.environ.get("VERITAS_ORIG", _os.path.join(_REPO,"docs","original_corpus")),
              "Original 50-file corpus", "VERITAS_ORIG")
man=[r for r in csv.DictReader(open(CORP+"/manifest.csv")) if r['subset'] in ('A','B')]

flips=[]; checked=0
allm=sorted(D._pipes)
for m in man:
    p=os.path.join(CORP,m['subset'],m['filename'])
    if not os.path.exists(p): continue
    raw=open(p,'rb').read()
    try: base=D.analyze(raw,m['filename'])
    except Exception: continue
    if base.label=='Inconclusive' and base.confidence is None: continue
    checked+=1
    for victim in allm:
        saved=D._pipes.pop(victim)
        try:
            deg=D.analyze(raw,m['filename'])
            if deg.label!=base.label:
                flips.append((m['filename'],m['ground_truth'],base.label,deg.label,victim.split('/')[-1]))
        except Exception: pass
        finally: D._pipes[victim]=saved

print(f"images checked: {checked}  (each with 4 single-model dropouts = {checked*4} trials)")
print(f"verdict flips: {len(flips)}")
for f in flips: print("  %-14s gt=%-4s %s -> %s  (dropped %s)"%f)
# how many flips produce a WRONG answer
bad=[f for f in flips if (('AI' in f[3])!=(f[1]=='ai')) and f[3]!='Inconclusive']
print(f"\nflips that produce a WRONG verdict: {len(bad)}")
for f in bad: print("  ",f)
