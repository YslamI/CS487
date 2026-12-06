"""Is the result order-dependent or stateful? Same images, different sequences."""
import json,os,urllib.request,mimetypes,time,random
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
def post(path):
    data=open(path,'rb').read(); b='----b%d'%int(time.time()*1e6)
    fn=os.path.basename(path)
    ct=mimetypes.guess_type(fn)[0] or 'application/octet-stream'
    body=(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{fn}"\r\n'
          f'Content-Type: {ct}\r\n\r\n').encode()+data+f'\r\n--{b}--\r\n'.encode()
    r=urllib.request.Request(URL,data=body,headers={'Content-Type':f'multipart/form-data; boundary={b}'})
    with urllib.request.urlopen(r,timeout=120) as resp: return json.loads(resp.read())

files=[os.path.join(CORP,'A',f) for f in sorted(os.listdir(CORP+'/A'))[:5]] + \
      [os.path.join(CORP,'B',f) for f in sorted(os.listdir(CORP+'/B'))[:5]]
files=[f for f in files if f.lower().endswith(('.jpg','.jpeg','.png'))]

base={}
for f in files:
    j=post(f); base[os.path.basename(f)]=(j.get('label'),j.get('confidence'))
print("baseline captured for",len(base),"images")

mismatch=[]
for trial in range(3):
    order=files[:]; random.shuffle(order)
    for f in order:
        j=post(f); k=os.path.basename(f)
        got=(j.get('label'),j.get('confidence'))
        if got!=base[k]: mismatch.append((trial,k,base[k],got))
print("shuffled-order trials: 3 passes over",len(files),"images")
print("MISMATCHES:",len(mismatch))
for m in mismatch[:10]: print("  ",m)
print("\nDeterministic across orderings:", len(mismatch)==0)
