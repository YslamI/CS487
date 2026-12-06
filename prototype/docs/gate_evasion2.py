"""Does downscaling cause honest abstention, or confidently WRONG answers?"""
import json,os,io,urllib.request,time
from PIL import Image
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


URL="http://127.0.0.1:8777/api/analyze"
CORP=_require(_os.environ.get("VERITAS_ORIG", _os.path.join(_REPO,"docs","original_corpus")),
              "Original 50-file corpus", "VERITAS_ORIG")
def post(buf,fn):
    b='----b%d'%int(time.time()*1e6)
    body=(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{fn}"\r\n'
          f'Content-Type: image/jpeg\r\n\r\n').encode()+buf+f'\r\n--{b}--\r\n'.encode()
    r=urllib.request.Request(URL,data=body,headers={'Content-Type':f'multipart/form-data; boundary={b}'})
    try:
        with urllib.request.urlopen(r,timeout=120) as resp: return resp.status,json.loads(resp.read())
    except urllib.error.HTTPError as e: return e.code,json.loads(e.read() or b'{}')

rows=[]
for sub,gt in (('A','ai'),('B','real')):
    for f in sorted(os.listdir(os.path.join(CORP,sub))):
        if not f.lower().endswith(('.jpg','.jpeg')): continue
        p=os.path.join(CORP,sub,f)
        img=Image.open(p).convert('RGB')
        for scale in (1.0,0.5,0.35,0.25):
            w,h=int(img.width*scale),int(img.height*scale)
            if min(w,h)<96: continue
            if scale==1.0: buf=open(p,'rb').read()
            else:
                b2=io.BytesIO(); img.resize((w,h),Image.LANCZOS).save(b2,'JPEG',quality=88); buf=b2.getvalue()
            s,j=post(buf,f)
            lab=j.get('label','ERR')
            pred = 'ai' if 'AI' in lab else ('real' if 'Real' in lab else 'inc')
            rows.append((f,gt,scale,lab,pred,j.get('quality_score'),j.get('confidence')))

from collections import defaultdict
agg=defaultdict(lambda:[0,0,0])  # scale -> [correct, wrong, inconclusive]
wrong=[]
for f,gt,sc,lab,pred,q,c in rows:
    i = 2 if pred=='inc' else (0 if pred==gt else 1)
    agg[sc][i]+=1
    if i==1: wrong.append((f,gt,sc,lab,q,c))
print(f"{'scale':>6} {'correct':>8} {'WRONG':>6} {'inconcl':>8}   decided-acc")
for sc in sorted(agg,reverse=True):
    c,w,i=agg[sc]; n=c+w
    print(f"{sc:>6} {c:>8} {w:>6} {i:>8}   {100*c/n if n else 0:5.1f}%  (n={n})")
print(f"\nconfidently WRONG verdicts caused by downscaling: {len(wrong)}")
for x in wrong: print("   %-14s gt=%-4s scale=%.2f -> %-14s q=%s conf=%s"%x)
