import json
M=['sdxl-detector','ai-image-detector-deploy','AI-image-detector','vit-real-fake-classification-v4']
corpus=[(r[1],r[5]) for r in json.load(open('corpus_results.json')) if r[5]]
port  =[(r[0],r[4]) for r in json.load(open('results.json')) if r[4]]
ALL = corpus+port

def metrics(data, w, thr):
    tot=sum(w)
    f=lambda pm: sum(w[i]*pm.get(M[i],0) for i in range(4))/tot
    tp=sum(1 for l,pm in data if l=='ai'   and f(pm)>thr)
    fn=sum(1 for l,pm in data if l=='ai'   and f(pm)<=thr)
    tn=sum(1 for l,pm in data if l=='real' and f(pm)<=thr)
    fp=sum(1 for l,pm in data if l=='real' and f(pm)>thr)
    return dict(acc=(tp+tn)/len(data), tp=tp, fn=fn, tn=tn, fp=fp,
                fpr=fp/(fp+tn) if (fp+tn) else 0.0)

rows=[]
for dw in [1,2,3,4,5]:
    for vw in [1,2,3]:
        for thr in [0.35,0.40,0.45,0.50,0.55]:
            w=[1,dw,1,vw]
            m=metrics(ALL,w,thr)
            rows.append((m['acc'],dw,vw,thr,m))
rows.sort(reverse=True, key=lambda x: x[0])

hdr = "%6s %4s %5s %7s %3s %3s %3s %3s %6s" % ('deploy','vit','thr','acc','TP','FN','TN','FP','FPR')
print('=== grid search over all 50 images ===')
print(hdr)
for acc,dw,vw,thr,m in rows[:12]:
    print("%6d %4d %5.2f %6.1f%% %3d %3d %3d %3d %5.1f%%" %
          (dw,vw,thr,acc*100,m['tp'],m['fn'],m['tn'],m['fp'],m['fpr']*100))

cur=metrics(ALL,[1,1,1,1],0.50)
print()
print("CURRENT [1,1,1,1] thr=0.50 -> acc=%.1f%% TP=%d FN=%d TN=%d FP=%d FPR=%.1f%%" %
      (cur['acc']*100,cur['tp'],cur['fn'],cur['tn'],cur['fp'],cur['fpr']*100))
