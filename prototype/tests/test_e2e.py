"""End-to-end execution of TEST_PLAN.md section 2, against the live HTTP API."""
import json, os, time, urllib.request, mimetypes, glob, hashlib, io

# Both are overridable so this runs on any machine:
#   VERITAS_URL     base URL of a running server (default local dev port)
#   VERITAS_CORPUS  path to the test corpus (subsets A/ B/ C/ D/ F/)
BASE = os.environ.get("VERITAS_URL", "http://127.0.0.1:8777")
CORP = os.environ.get(
    "VERITAS_CORPUS",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "docs", "normalized_corpus"),
)
if not os.path.isdir(CORP):
    raise SystemExit(
        f"Test corpus not found at {CORP}.\n"
        f"Set VERITAS_CORPUS to the directory holding subsets A/ B/ C/ D/ F/."
    )
results=[]

def post(path, filename, data):
    b="----cs487bound"
    ct=mimetypes.guess_type(filename)[0] or "application/octet-stream"
    body=(f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
          f"Content-Type: {ct}\r\n\r\n").encode()+data+f"\r\n--{b}--\r\n".encode()
    req=urllib.request.Request(BASE+path, data=body,
        headers={"Content-Type":f"multipart/form-data; boundary={b}"})
    t=time.perf_counter()
    try:
        with urllib.request.urlopen(req,timeout=120) as r:
            return r.status, json.loads(r.read()), (time.perf_counter()-t)*1000
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read()), (time.perf_counter()-t)*1000

def rec(tc,title,req,passed,detail):
    results.append(dict(id=tc,title=title,requirement=req,passed=passed,detail=detail))
    print(f"  [{'PASS' if passed else 'FAIL'}] {tc} {title}")
    print(f"         {detail}")

def load(p): return open(p,"rb").read()
A=sorted(glob.glob(f"{CORP}/A/*.jpg")); B=sorted(glob.glob(f"{CORP}/B/*.jpg"))

# Subset B (authentic photographs) is deliberately NOT committed: our sources
# were Pexels, whose terms forbid redistributing their content standalone,
# including content altered only by resizing or cropping - which is exactly our
# normalisation. See docs/normalized_corpus/SOURCES.md to recreate it.
#
# Cases needing B are SKIPPED rather than failed, and never counted as passes.
# Previously they indexed B[0] unguarded and the whole run died on case 2.2.
def need_B(n):
    return len(B) > n
def skip_B(tc, title, req, why="requires subset B, which is not distributable"):
    results.append({"test_case":tc,"title":title,"requirement":req,
                    "passed":None,"skipped":True,"detail":why})
    print(f"  [SKIP] {tc} {title}")
    print(f"         {why}")
C=sorted(glob.glob(f"{CORP}/C/*.jpg")); F=sorted(glob.glob(f"{CORP}/F/*"))

print("="*70); print("END-TO-END TEST EXECUTION — TEST_PLAN.md Section 2"); print("="*70)

# 2.1 Standard AI classification and labeling
s,j,ms=post("/api/analyze",os.path.basename(A[0]),load(A[0]))
ok = s==200 and j.get("label")=="AI-Generated" and j.get("confidence") is not None and j.get("explanation")
rec("2.1","Standard AI Image Classification and Labeling","3.1.1-3.1.6, 3.1.9",ok,
    f"HTTP {s}, label={j.get('label')}, conf={j.get('confidence')}, has_explanation={bool(j.get('explanation'))}")

# 2.2 Authentic classification + export fields present
if not need_B(0):
    skip_B("2.2","Standard Authentic Classification and Results Export","3.1.2,3.1.3,3.1.10")
else:
  s,j,ms=post("/api/analyze",os.path.basename(B[0]),load(B[0]))
  need=["label","confidence","explanation","quality_note","raw_scores","width","height"]
  ok = s==200 and j.get("label")=="Real/Authentic" and all(k in j for k in need)
  rec("2.2","Standard Authentic Classification and Results Export","3.1.2,3.1.3,3.1.10",ok,
      f"HTTP {s}, label={j.get('label')}, export fields present={all(k in j for k in need)}")

# 2.3 Error handling
errs=[]
for f in F:
    s,j,ms=post("/api/analyze",os.path.basename(f),load(f))
    errs.append((os.path.basename(f), s, j.get("error","")[:40]))
ok = bool(errs) and all(s==400 for _,s,_ in errs)  # empty list must NOT pass
rec("2.3","Error Handling for Unsupported and Corrupted Files","3.1.7",ok,
    f"{sum(1 for _,s,_ in errs if s==400)}/{len(errs)} rejected with HTTP 400")

# 2.4 Input size boundary
from PIL import Image
big=Image.new("RGB",(6000,6000),(120,80,40)); bb=io.BytesIO(); big.save(bb,"JPEG",quality=95)
oversized=bb.getvalue()
while len(oversized) < 16*1024*1024: oversized += b"\x00"*(1024*1024)
s1,j1,_=post("/api/analyze","huge.jpg",oversized)
tiny=Image.new("RGB",(48,48),"red"); tb=io.BytesIO(); tiny.save(tb,"PNG")
s2,j2,_=post("/api/analyze","tiny.png",tb.getvalue())
ok = s1==400 and s2==400
rec("2.4","Input Size Boundary","3.1.7",ok,
    f"oversized->HTTP {s1} ({j1.get('error','')[:34]}); undersized->HTTP {s2}")

# 2.5 Multiple consecutive analyses (no restart)
labs=[]
_seq = [A[1],B[1],A[2],B[2]] if need_B(2) else [A[1],A[2],A[3],A[4]]
for f in _seq:
    s,j,_=post("/api/analyze",os.path.basename(f),load(f)); labs.append((os.path.basename(f),s,j.get("label")))
ok=all(s==200 for _,s,_ in labs)
rec("2.5","Multiple Consecutive Image Analysis","3.1.8",ok,
    f"{sum(1 for _,s,_ in labs if s==200)}/4 succeeded without restart: {[l for _,_,l in labs]}")

# 2.6 Reliability: same image repeated
img=load(A[3]); outs=[]
for _ in range(5):
    s,j,_=post("/api/analyze","rel.jpg",img)
    outs.append((j.get("label"),j.get("confidence")))
ok=len(set(outs))==1
rec("2.6","Reliability and Consistency Across Sessions","3.2.2",ok,
    f"5 identical uploads -> {len(set(outs))} distinct result(s): {outs[0]}")

# 2.7 Privacy: nothing written to disk
_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
before=set(glob.glob(f"{_REPO}/**/*",recursive=True))
_probe = B[2] if need_B(2) else A[0]
s,j,_=post("/api/analyze","privacy_probe.jpg",load(_probe))
after=set(glob.glob(f"{_REPO}/**/*",recursive=True))
newf=after-before
ok = s==200 and not newf
rec("2.7","Privacy of Uploaded Images","3.2.3",ok,
    f"files created on server during analysis: {len(newf)} {list(newf)[:2]}")

# 2.8 Accuracy measurement over corpus
tp=fn=tn=fp=inc=0
for f in A+B:
    gt="ai" if "/A/" in f else "real"
    s,j,_=post("/api/analyze",os.path.basename(f),load(f))
    if j.get("inconclusive"): inc+=1; continue
    pa=j.get("label")=="AI-Generated"
    if gt=="ai": tp+=pa; fn+= not pa
    else: fp+=pa; tn+= not pa
n=tp+fn+tn+fp
acc=100*(tp+tn)/n if n else 0
fpr=100*fp/(fp+tn) if fp+tn else 0
fnr=100*fn/(fn+tp) if fn+tp else 0
# The project reports FPR 9.1% (1/11) with a 95% CI up to 41.3%. Asserting
# fpr==0 would demand a figure the team does not claim; assert it stays inside
# the published interval instead.
# Without subset B there are no authentic images, so FPR has no denominator.
# Report that honestly rather than printing a 0.0% that means "never measured".
_fp_measured = (fp+tn) > 0
ok = n > 0 and (not _fp_measured or fpr <= 41.3)
# With only one class present, "accuracy" and "FPR" are not the published
# figures and must not be printed as though they were. Reporting 100%/0.0%
# off a single-class corpus is precisely the error this project documents.
if _fp_measured:
    _detail = (f"n={n} decided, {inc} inconclusive | "
               f"accuracy={acc:.1f}% FPR={fpr:.1f}% FNR={fnr:.1f}%")
else:
    _detail = (f"n={n} decided, {inc} inconclusive | AI-class recall={acc:.1f}% "
               f"(FNR={fnr:.1f}%). NOT the published accuracy: this corpus has no "
               f"authentic images, so accuracy and FPR are undefined. The reported "
               f"95.7% / FPR 9.1% needs subset B - see SOURCES.md.")
rec("2.8","Classification Accuracy Measurement","3.2.1",ok,_detail)

# 2.9 Availability window
up=0; lat=[]
for _ in range(30):
    t=time.perf_counter()
    try:
        with urllib.request.urlopen(BASE+"/api/health",timeout=10) as r:
            if r.status==200: up+=1
    except Exception: pass
    lat.append((time.perf_counter()-t)*1000)
ok = up==30
rec("2.9","Availability Observation Window","3.2.6",ok,
    f"{up}/30 health probes OK ({100*up/30:.1f}% uptime), median {sorted(lat)[15]:.1f}ms")

# 2.10 Degraded image edge case
degr=[]
for f in C[:4]:
    st,j,_=post("/api/analyze",os.path.basename(f),load(f))
    degr.append((os.path.basename(f), j.get("label"), j.get("quality_score"), st))
# Must actually inspect the responses collected above. The previous form,
# all(s==200 for _ in [1]), iterated a dummy list and read a leaked `s` from
# an earlier test's loop, so it could not fail for any behaviour of the system.
ok = len(degr)>0 and all(st==200 and lbl for _,lbl,_,st in degr)
rec("2.10","Degraded Image Edge Case","3.1.7, 3.2.1",ok,
    f"handled without crash: {[l for _,l,_,_ in degr]}")

# 2.11 Ambiguous input -> inconclusive honoured
amb=[]
for f in C:
    s,j,_=post("/api/analyze",os.path.basename(f),load(f))
    amb.append(j.get("inconclusive"))
ok = any(amb)
rec("2.11","Ambiguous Input Handling","3.1.3,3.1.4",ok,
    f"{sum(1 for x in amb if x)}/{len(amb)} degraded images returned Inconclusive rather than a guess")

# 2.12 Interrupted analysis recovery
s,j,_=post("/api/analyze","trunc.jpg",load(A[4])[:300])
s2,j2,_=post("/api/analyze",os.path.basename(A[4]),load(A[4]))
ok = s==400 and s2==200
rec("2.12","Interrupted Analysis Recovery","3.1.7,3.2.2",ok,
    f"truncated->HTTP {s}; subsequent valid upload->HTTP {s2} ({j2.get('label')}) — service recovered")

print("\n"+"="*70)
_skipped = [r for r in results if r.get("skipped")]
_ran     = [r for r in results if not r.get("skipped")]
p = sum(1 for r in _ran if r["passed"])
print(f"RESULT: {p}/{len(_ran)} test cases PASSED")
if _skipped:
    print(f"        {len(_skipped)} skipped (corpus subset not distributable): "
          + ", ".join(r["test_case"] for r in _skipped))
    print("        See docs/normalized_corpus/SOURCES.md to recreate subset B")
    print("        and run the full suite with VERITAS_CORPUS=<your corpus>.")
print("="*70)
# A skipped case must never be mistaken for a passing one.
raise SystemExit(0 if p == len(_ran) else 1)
json.dump(results, open(os.environ.get("VERITAS_RESULTS",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "e2e_results.json")), "w"), indent=2)
