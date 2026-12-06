#!/usr/bin/env python3
import csv, json, sys
from collections import Counter
from pathlib import Path
import numpy as np
from score_patoshi_pattern_v3 import MIN_ANCHORS, support

def synthetic(seed,count):
 rng=np.random.default_rng(seed); out=Counter(); H=np.arange(480); q=244
 for j in range(count):
  method=("known steep branch","wrong branch","crossing / matched nonce","crossing / different nonce")[j%4]
  a,b=rng.uniform(7,21,2)
  while abs(a-b)<4: b=rng.uniform(2,22)
  crossing=q if "crossing" in method else rng.choice([q-60,q+60])
  bend=rng.uniform(-2.3,2.3)
  p=7200+a*(H-q)+bend*np.maximum(H-q,0)
  z=p[crossing]+b*(H-crossing)
  cls=rng.choice(3,size=len(H),p=[.125,.135,.74])
  X=np.where(cls==0,p,np.where(cls==1,z,rng.uniform(150,16000,size=len(H))))+rng.normal(0,4.5,len(H))
  N=np.where(cls==0,True,np.where(cls==1,method!="crossing / different nonce",rng.random(len(H))<.2))
  Y=(cls==0).astype(float)
  # The scorer never sees the candidate or query-group labels.
  Y[q-4:q+60]=np.nan
  X[q]=z[q] if method=="wrong branch" else p[q];N[q]=True
  out[method,"total"]+=1
  for k in (MIN_ANCHORS,):
   out[method,str(k)]+=support(H,X,N,Y,q,k) is not None
 return {" / ".join(k):v for k,v in out.items()}


if __name__=="__main__":
 outcomes={str(seed):synthetic(seed,480) for seed in (851076,622937,941143)}
 total={}
 for s in outcomes.values():
  for k,n in s.items():total[k]=total.get(k,0)+n
 assert total["known steep branch / 5"]>=140,total
 assert total["wrong branch / 5"]==0,total
 # No counterfeit near crossing becomes Strong; leave tolerance for a
 # severely undersampled counterpart and report exact counts, not guarantees.
 assert total["crossing / matched nonce / 5"]+total["crossing / different nonce / 5"]<=5,total
 result={"cases_per_seed":480,"seeds":outcomes,"total":total}
 print(json.dumps(result,indent=2))
 if len(sys.argv)>1:Path(sys.argv[1]).write_text(json.dumps(result,indent=2)+"\n")
