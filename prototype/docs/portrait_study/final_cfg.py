import json
M=['sdxl-detector','ai-image-detector-deploy','AI-image-detector','vit-real-fake-classification-v4']
corpus=[(r[1],r[5]) for r in json.load(open('corpus_results.json')) if r[5]]
port  =[(r[0],r[4]) for r in json.load(open('results.json')) if r[4]]

def rep(name,data,w,thr):
    tot=sum(w); f=lambda pm: sum(w[i]*pm.get(M[i],0) for i in range(4))/tot
    tp=sum(1 for l,pm in data if l=='ai' and f(pm)>thr)
    fn=sum(1 for l,pm in data if l=='ai' and f(pm)<=thr)
    tn=sum(1 for l,pm in data if l=='real' and f(pm)<=thr)
    fp=sum(1 for l,pm in data if l=='real' and f(pm)>thr)
    n=len(data)
    print("  %-14s acc %5.1f%%  AIcaught %2d/%-2d  REALok %2d/%-2d  FP %d" %
          (name,(tp+tn)/n*100,tp,tp+fn,tn,tn+fp,fp))

for label,w,thr in [("CURRENT",[1,1,1,1],0.50), ("PROPOSED",[1,3,1,1],0.45)]:
    print("%s  weights=%s threshold=%.2f" % (label,w,thr))
    rep("corpus(32)",corpus,w,thr)
    rep("portraits(18)",port,w,thr)
    rep("combined(50)",corpus+port,w,thr)
    print()

# where does the abstention band land under the new config?
w=[1,3,1,1]; tot=sum(w)
f=lambda pm: sum(w[i]*pm.get(M[i],0) for i in range(4))/tot
sc=sorted(f(pm) for l,pm in corpus+port)
print("Score distribution under proposed weights:")
print("  min %.3f  p25 %.3f  median %.3f  p75 %.3f  max %.3f" %
      (sc[0],sc[len(sc)//4],sc[len(sc)//2],sc[3*len(sc)//4],sc[-1]))
near=sum(1 for s in sc if abs(s-0.45)<=0.05)
print("  images within +/-0.05 of 0.45: %d of %d" % (near,len(sc)))
