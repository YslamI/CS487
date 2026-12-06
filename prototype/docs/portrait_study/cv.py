import json, random
M=['sdxl-detector','ai-image-detector-deploy','AI-image-detector','vit-real-fake-classification-v4']
corpus=[(r[1],r[5]) for r in json.load(open('corpus_results.json')) if r[5]]
port  =[(r[0],r[4]) for r in json.load(open('results.json')) if r[4]]
ALL=corpus+port

def acc(data,w,thr):
    tot=sum(w); f=lambda pm: sum(w[i]*pm.get(M[i],0) for i in range(4))/tot
    ok=sum(1 for l,pm in data if (f(pm)>thr)==(l=='ai'))
    return ok/len(data)

GRID=[([1,dw,1,vw],thr) for dw in [1,2,3,4,5] for vw in [1,2,3]
                        for thr in [0.35,0.40,0.45,0.50,0.55]]

random.seed(0)
tuned_scores=[]; base_scores=[]
for trial in range(200):
    d=ALL[:]; random.shuffle(d)
    k=len(d)//2
    train,test=d[:k],d[k:]
    # pick best config on TRAIN only
    bw,bt=max(GRID, key=lambda g: acc(train,g[0],g[1]))
    tuned_scores.append(acc(test,bw,bt))
    base_scores.append(acc(test,[1,1,1,1],0.50))

m=lambda x: sum(x)/len(x)
print("Held-out test accuracy, 200 random 50/50 splits")
print("  current [1,1,1,1] thr .50 : %.1f%%" % (m(base_scores)*100))
print("  tuned on train half       : %.1f%%" % (m(tuned_scores)*100))
print("  mean gain                 : %+.1f pts" % ((m(tuned_scores)-m(base_scores))*100))
wins=sum(1 for a,b in zip(tuned_scores,base_scores) if a>b)
ties=sum(1 for a,b in zip(tuned_scores,base_scores) if a==b)
print("  tuned better in %d/200, tie %d, worse %d" % (wins,ties,200-wins-ties))
