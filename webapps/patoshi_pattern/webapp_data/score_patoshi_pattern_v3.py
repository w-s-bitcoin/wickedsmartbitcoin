#!/usr/bin/env python3
"""Late steep-ridge corroboration over a frozen trajectory-v2 baseline."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import runpy
from collections import Counter
from pathlib import Path

import numpy as np

VERSION = "trajectory-v3"
LATE_START, LATE_END = 40000, 54316
BASELINE_FLOOR = .50

BANDS=((0,3.0),(3.0,8.0),(8.0,16.0),(16.0,45.0))
def near_ridges(h,x,n, i, radius=86):
    l=max(i-radius,0); r=min(i+radius+1,len(h))
    off=h[l:r]-h[i]; v=x[l:r]
    # Pair seeds from either side; remove the query and neighboring two heights.
    a,b=np.flatnonzero(off<=-3),np.flatnonzero(off>=3)
    if len(a)<3 or len(b)<3: return []
    d=off[b][None,:]-off[a][:,None]
    m=(v[b][None,:]-v[a][:,None])/d
    z=v[a][:,None]-off[a][:,None]*m
    # Fit geometry without candidate; read matching line proposals only.
    mask=(abs(z-x[i])<=29)&(d>=22)&(m>=0)&(m<=45)
    sm=m[mask]; sz=z[mask]
    if not len(sm): return []
    out=[]
    for lo,hi in BANDS:
        pick=(sm>=lo)&(sm<hi)
        if not np.any(pick): continue
        slopes,intercepts=sm[pick],sz[pick]
        # Keep proposals in each slope band rather than letting dense tracks win all slots.
        bins=np.floor(slopes/.55).astype(int)
        centers=np.floor((intercepts-x[i]+34)/12).astype(int)
        keys=(bins*8+centers)
        vals,freq=np.unique(keys,return_counts=True)
        for key in vals[np.argsort(freq)[-7:]]:
            group=keys==key
            s=float(np.median(slopes[group])); p=float(np.median(intercepts[group]))
            for _ in range(2):
                err=v-(s*off+p); use=(abs(err)<=22)&(abs(off)>=3)
                if np.count_nonzero(use)<5: break
                t=off[use]; y=v[use]; tx=t-t.mean()
                s=float(np.dot(tx,y-y.mean())/np.dot(tx,tx)); p=float(y.mean()-s*t.mean())
            err=v-(s*off+p); use=(abs(err)<=18)&(abs(off)>=3)
            before=int(np.count_nonzero(use&(off<0))); after=int(np.count_nonzero(use&(off>0)))
            if min(before,after)<2 or before+after<6 or abs(p-x[i])>22 or not lo-.3<=s<=hi+.3:
                continue
            null=np.median([np.count_nonzero((abs(err-j)<=18)&(abs(off)>=3)) for j in (-90,-60,60,90)])
            if before+after-null<4: continue
            nonce=int(n[l:r][use].sum())
            counts=before+after
            rank=math.sqrt(before*after)-.1*abs(p-x[i])-.35*null
            out.append((rank, s, p, counts, nonce, min(before,after), abs(p-x[i]), float(null)))
    return sorted(out,reverse=True)

RADII=(64,86,112)
MIN_ANCHORS=5

def anchor_counts(h,x,labels,i,line, *, group=48,purge=10):
    """Attach a geometry-only fit to reference labels outside the whole query group."""
    _,s,p,*_=line
    lo=max(0,i-132); hi=min(len(h),i+133)
    dh=h[lo:hi]-h[i]
    # Whole query group and both buffers are excluded as reference labels.
    group_start=(int(h[i])//group)*group
    outside=(h[lo:hi]<group_start-purge)|(h[lo:hi]>=group_start+group+purge)
    d=abs(x[lo:hi]-(p+s*dh))
    mask=(d<=30)&outside&np.isfinite(labels[lo:hi])
    pos=mask&(labels[lo:hi]==1); neg=mask&(labels[lo:hi]==0)
    return int(pos.sum()),int(neg.sum()),int((pos&(dh<0)).sum()),int((pos&(dh>0)).sum())

def radius_vote(h,x,n,labels,i,radius,min_anchors=MIN_ANCHORS):
    lines=near_ridges(h,x,n,i,radius)
    if not lines: return None
    candidates=[]
    for line in lines:
        _,s,_,count,nonce,_,resid,_=line
        if s<4 or count<7 or nonce<count-1 or resid>14:continue
        a,b,l,r=anchor_counts(h,x,labels,i,line)
        if a<min_anchors or min(l,r)<1 or a<4*b:continue
        candidates.append((line,a,b))
    if not candidates: return None
    strongest=candidates[0]
    main,a,b=strongest
    # A nearby distinct, well-anchored competing ridge is an actual crossing veto.
    for other in lines:
        if other is main:continue
        if (abs(other[1]-main[1])<=1.5 and abs(other[2]-main[2])<=15) or other[6]>17:continue
        ca,cb,_,_=anchor_counts(h,x,labels,i,other)
        if cb>=4 and cb>=2*ca and other[0]>=main[0]-1.2:
            return None
    return (main,a,b)

def rival_anchor_fit(h,x,labels,i,preferred_slope):
    lo=max(0,i-142); hi=min(len(h),i+143)
    dh=h[lo:hi]-h[i]; v=x[lo:hi]
    group=(int(h[i])//48)*48
    valid=((h[lo:hi]<group-10)|(h[lo:hi]>=group+58))&(labels[lo:hi]==0)
    l=np.flatnonzero(valid&(dh<=-8)); r=np.flatnonzero(valid&(dh>=8))
    if not len(l) or not len(r): return False
    sl=(v[r][None,:]-v[l][:,None])/(dh[r][None,:]-dh[l][:,None])
    it=v[l][:,None]-dh[l][:,None]*sl
    good=(abs(it-x[i])<=16)&(sl>=0)&(sl<=45)&(abs(sl-preferred_slope)>=1.75)
    for m,b in zip(sl[good],it[good]):
        residual=abs(v-(b+m*dh))
        members=valid&(residual<=20)
        if np.count_nonzero(members&(dh<0))>=2 and np.count_nonzero(members&(dh>0))>=2:
            return True
    return False


def support(h,x,n,labels,i,min_anchors=MIN_ANCHORS):
    if not n[i]: return None
    found=[v for rad in RADII if (v:=radius_vote(h,x,n,labels,i,rad,min_anchors))]
    # Require the same local branch to be recovered in at least two radii.
    for a in range(len(found)):
        group=[j for j in found if abs(j[0][1]-found[a][0][1])<=1.5 and abs(j[0][2]-found[a][0][2])<=12]
        if len(group)>=2 and not rival_anchor_fit(h,x,labels,i,found[a][0][1]):
            votes=len(group)
            nref=min(t[1] for t in group)
            # A bounded descriptive index: moderate corroboration, never certainty.
            score=.66+.04*(votes-2)+.08*(1-math.exp(-max(0,nref-min_anchors)/5))
            return (score,votes,nref)
    return None


def load_rows(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def analyze(repo, report, output):
    directory=repo/"webapps/patoshi_pattern/webapp_data"
    base_path=directory/"patoshi_blocks.csv"
    reference_path=directory/"patoshi_pattern_support.csv"
    canonical=load_rows(repo/"assets/block_data_0_99999.csv")
    rows=load_rows(base_path)
    base=load_rows(reference_path)
    H=np.asarray([int(r["height"]) for r in rows])
    assert np.array_equal(H,np.arange(len(rows)))
    assert all(int(b["block_height"])==i for i,b in enumerate(canonical))
    X=np.asarray([int(r["extranonce"]) for r in rows])
    T=np.asarray([int(r["timestamp"]) for r in rows],dtype=float)/86400
    Y=np.asarray([int(r["patoshi_updated"]) for r in rows],dtype=float)
    z=np.asarray([int(b["nonce"])&255 for b in canonical])
    N=(z<=9)|((z>=19)&(z<=58))
    old=runpy.run_path(str(directory/"score_patoshi_pattern.py"))
    known={int(row["height"]):row for row in base}
    assert len(known)==len(base)
    out=[]; changes=[]; control_vetoes=[]; counters=Counter()
    for i in range(len(rows)):
        original=known.get(i)
        if original is not None:
            assert original["block_hash"]==canonical[i]["block_hash"]
        if Y[i] and original is not None:
            row=dict(original)
        else:
            row=None
        if LATE_START<=i<=LATE_END and N[i] and (not Y[i] or (row and row["band"]=="ambiguous")):
            local=support(H,X,N,Y,i)
            if local is not None:
                if Y[i]:
                    score,band=float(row["score"]),row["band"]
                else:
                    # Evaluate candidate controls with the same broad v2 gate.
                    ref=old["fold_reference"](H,(i//144)%10)
                    collected=[]
                    for c,gap in ((H/144,1/144),(T,10/1440)):
                        collected.append([old["line_support"](c[m]-c[i],X[m]-X[i],gap)
                            for k in (1,0) for m in [ref&(Y==k)&(abs(c-c[i])<=8)]])
                    score,band=old["verdict"](*collected,bool(N[i]))
                slice_name="48000+" if i>=48000 else "40000-47999"
                split="confirmation" if (i//512)%3==2 else "development"
                ok=band=="ambiguous" and score is not None and score>=BASELINE_FLOOR
                if Y[i] and ok:
                    value,votes,anchors=local
                    row.update(score=f"{max(score,value):.6f}",band="strong")
                    changes.append(dict(height=i,prior=score,score=float(row["score"]),
                                        slope_windows=votes,reference_anchors=anchors))
                    counters[slice_name,split,"promoted labels"]+=1
                elif not Y[i]:
                    control_vetoes.append(dict(height=i,prior_score=score,prior_band=band,passed=bool(ok)))
                    if ok:counters[slice_name,split,"new strong controls"]+=1
        if row is not None:out.append(row)
    assert not any(x["passed"] for x in control_vetoes)
    assert all(int(r["height"]) not in (30172,30178) for r in out)
    with output.open("w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=["height","block_hash","score","band"],lineterminator="\n")
        writer.writeheader();writer.writerows(out)
    fingerprint=hashlib.sha256()
    for i in range(len(rows)):
        fingerprint.update(f"{i},{X[i]},{rows[i]['patoshi_updated']},{canonical[i]['block_hash']},{canonical[i]['nonce']}\n".encode())
    info={"version":VERSION,"geometry_reference_sha256":fingerprint.hexdigest(),
          "v2_snapshot_sha256":hashlib.sha256(reference_path.read_bytes()).hexdigest(),
          "covered_candidate_heights":[LATE_START,LATE_END],"baseline_floor":BASELINE_FLOOR,
          "numeric_scores":sum(bool(r["score"]) for r in out),
          "positive_reference_updates":{"/".join(k):n for k,n in sorted(counters.items())},
          "late_comparison_blocks":int(np.count_nonzero(Y[LATE_START:LATE_END+1]==0)),
          "nonlabel_local_matches":control_vetoes,
          "bands":dict(Counter(r["band"] for r in out)),
          "changed":changes}
    report.write_text(json.dumps(info,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in info.items() if k not in {"changed"}},indent=2))
    return info


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo",type=Path)
    parser.add_argument("output_csv",type=Path)
    parser.add_argument("report_json",type=Path)
    args=parser.parse_args()
    analyze(args.repo,args.report_json,args.output_csv)
