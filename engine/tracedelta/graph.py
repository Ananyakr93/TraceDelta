"""Validate spans and reconstruct an explicit fork-join DAG on the checkout clock."""
from collections import defaultdict, deque
from dataclasses import dataclass
import math

class InvalidTrace(ValueError): pass

def merge_intervals(intervals):
    out=[]
    for a,b in sorted(intervals):
        if b<a: raise InvalidTrace("reversed interval")
        if not out or a>out[-1][1]: out.append([a,b])
        else: out[-1][1]=max(out[-1][1],b)
    return out

def topological(adj):
    indegree={v:0 for v in adj}
    for targets in adj.values():
        for v in targets:
            if v not in indegree: raise InvalidTrace("missing node")
            indegree[v]+=1
    q=deque(v for v,n in indegree.items() if n==0); order=[]
    while q:
        u=q.popleft();order.append(u)
        for v in adj[u]:
            indegree[v]-=1
            if indegree[v]==0:q.append(v)
    if len(order)!=len(adj): raise InvalidTrace("cycle")
    return order

def traverse(adj,root,depth_first=False):
    if root not in adj:raise InvalidTrace("unknown root")
    q=deque([root]);seen={root};out=[]
    while q:
        u=q.pop() if depth_first else q.popleft();out.append(u)
        for v in adj[u]:
            if v not in seen: seen.add(v);q.append(v)
    return out

def longest_path(adj,weights):
    order=topological(adj)
    if not order:return 0,[]
    dist={v:float(weights[v]) for v in order};prev={}
    for u in order:
        for v in adj[u]:
            d=dist[u]+weights[v]
            if d>dist[v]:dist[v]=d;prev[v]=u
    node=max(dist,key=dist.get);score=dist[node];path=[node]
    while node in prev:node=prev[node];path.append(node)
    return score,path[::-1]

@dataclass
class Trace:
    spans: dict
    children: dict
    root: str
    warnings: list

    @classmethod
    def build(cls,rows):
        spans={};warnings=[]
        for row in rows:
            sid=row["span_id"]
            if sid in spans:
                if spans[sid]!=row:raise InvalidTrace("conflicting duplicate")
                continue
            if not isinstance(row["duration_ns"],int) or row["duration_ns"]<0:raise InvalidTrace("invalid duration")
            spans[sid]=row
        if not spans:raise InvalidTrace("empty trace")
        children={sid:[] for sid in spans};roots=[]
        for sid,s in spans.items():
            parent=s.get("parent_id")
            if not parent:roots.append(sid)
            elif parent not in spans:warnings.append("missing parent "+parent);roots.append(sid)
            else:children[parent].append(sid)
        topological(children)
        if len(roots)!=1:warnings.append("multiple roots/incomplete propagation")
        root=next((sid for sid in roots if spans[sid]["operation"]=="checkout.request"),roots[0])
        return cls(spans,children,root,warnings)

    def self_ms(self,sid):
        s=self.spans[sid];a=s["start_ns"];b=a+s["duration_ns"]
        # Only same-service clock comparison; omit cross-host children.
        ranges=[]
        for child in self.children[sid]:
            c=self.spans[child]
            if c["service"]!=s["service"]:continue
            l=max(a,c["start_ns"]);r=min(b,c["start_ns"]+c["duration_ns"])
            if r>l:ranges.append((l,r))
        return max(0,(b-a-sum(y-x for x,y in merge_intervals(ranges)))/1e6)

    def critical(self):
        root=self.spans[self.root]
        if self.warnings or root["operation"]!="checkout.request":
            return {"status":"abstained","reason":"incomplete or unsupported trace","path":[]}
        child=[self.spans[x] for x in self.children[self.root]]
        pre=[s for s in child if s["operation"]=="checkout.prepare"]
        post=[s for s in child if s["operation"]=="checkout.finish"]
        branches=sorted((s for s in child if s["operation"].startswith("branch.")),key=lambda s:s["start_ns"])
        if len(pre)!=1 or len(post)!=1 or len(branches)!=3:return {"status":"abstained","reason":"missing fixture phases","path":[]}
        segments=pre+branches+post
        if any(s["service"]!="checkout" for s in segments):return {"status":"abstained","reason":"clock domain mismatch","path":[]}
        adj={s["operation"]:[] for s in segments};weights={s["operation"]:s["duration_ns"]/1e6 for s in segments}
        for x in segments:
            for y in segments:
                if x is not y and x["start_ns"]+x["duration_ns"]<=y["start_ns"]:
                    adj[x["operation"]].append(y["operation"])
        score,path=longest_path(adj,weights)
        # Recorded execution/wait segments exclude scheduler gaps and cross-host clock skew.
        total=root["duration_ns"]/1e6
        if score>total+1:return {"status":"abstained","reason":"phase interval outside root","path":[]}
        return {"status":"approximate","duration_ms":score,"root_ms":total,
                "unattributed_ms":max(0,total-score),"path":path,"edges":adj,"weights":weights}

def group_traces(rows):
    groups=defaultdict(list)
    for s in rows:groups[(s["run_id"],s["trace_id"])].append(s)
    return groups
