"""Grouped ranking evaluation; saved models are local trusted artifacts only."""
import json,time
from pathlib import Path
import numpy as np
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder,StandardScaler
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import RandomForestClassifier,GradientBoostingClassifier
from sklearn.model_selection import GroupKFold,GridSearchCV
from sklearn.calibration import CalibratedClassifierCV
from sklearn.metrics import brier_score_loss,precision_recall_fscore_support
from sklearn.inspection import permutation_importance
from .store import dump
from .rank import CANDIDATES
import joblib
FEATURES=["self_ms_delta","total_ms_delta","calls_delta","error_rate_delta","critical_delta","retry_count_delta","wait_ratio_delta","candidate_ms","path_fraction","missing"]
def matrix(data):
    # Numerically measured input plus operation identity; no scenario/severity/run labels.
    return np.array([[float(r.get(k,0)) for k in FEATURES]+[float(r["hypothesis"]==k) for k in CANDIDATES] for r in data])
def metrics(groups,scores):
    ranks=[];recalls=[];labels=[];pred=[];prob=[]
    offset=0
    for g in groups:
        n=len(g["features"]);s=scores[offset:offset+n];offset+=n
        indexed=sorted(range(n),key=lambda i:s[i],reverse=True);truth=set(g["truth"])
        found=[i+1 for i,j in enumerate(indexed) if g["features"][j]["hypothesis"] in truth]
        if truth:
            ranks.append(min(found) if found else n+1);recalls.append(sum(x<=3 for x in found)/len(truth))
        labels.extend(int(x["hypothesis"] in truth) for x in g["features"]);prob.extend(s);pred.extend(int(v>=.5) for v in s)
    p,r,f,_=precision_recall_fscore_support(labels,pred,average="binary",zero_division=0)
    return {"hit_at_1":float(np.mean([x==1 for x in ranks])) if ranks else None,"hit_at_3":float(np.mean([x<=3 for x in ranks])) if ranks else None,
            "mrr":float(np.mean([1/x for x in ranks])) if ranks else None,"multi_fault_recall_at_3":float(np.mean(recalls)) if recalls else None,
            "precision":float(p),"recall":float(r),"f1":float(f),"brier":float(brier_score_loss(labels,np.clip(prob,0,1))),"fault_groups":len(ranks),"groups":len(groups)}
def train(dataset,out):
    groups=[json.loads(x) for x in Path(dataset).read_text().splitlines()]
    # Severity-3 is held out entirely; if pilot is too sparse, abstain rather than fake score.
    train_groups=[g for g in groups if not g["scenario"].endswith("-3") and not g["scenario"].startswith("multi-") and g["scenario"]!="control"]
    tests=[g for g in groups if g not in train_groups]
    if len(train_groups)<10 or not tests:raise ValueError("collect pilot or research dataset first")
    def arrays(gs):
        rows=[r for g in gs for r in g["features"]]
        y=np.array([int(r["hypothesis"] in g["truth"]) for g in gs for r in g["features"]])
        grp=np.array([g["scenario"] for g in gs for r in g["features"]])
        return matrix(rows),y,grp,rows
    X,y,G,rows=arrays(train_groups);Xt,yt,Gt,rt=arrays(tests)
    models={
        "logistic":(LogisticRegression(max_iter=2000,class_weight="balanced",random_state=42),{"model__C":[.1,1,10]}),
        "forest":(RandomForestClassifier(n_estimators=80,class_weight="balanced",random_state=42,n_jobs=1),{"model__max_depth":[3,6,None]}),
        "boosting":(GradientBoostingClassifier(n_estimators=60,random_state=42),{"model__max_depth":[1,2,3]})}
    cv=list(GroupKFold(3).split(X,y,G));scores={};fitted={}
    for name,(model,params) in models.items():
        pipeline=Pipeline([("missing",SimpleImputer(strategy="median")),("scale",StandardScaler()),("model",model)])
        search=GridSearchCV(pipeline,params,cv=cv,scoring="average_precision",n_jobs=1);search.fit(X,y)
        calibrated=CalibratedClassifierCV(search.best_estimator_,cv=cv,method="sigmoid");calibrated.fit(X,y)
        t=time.perf_counter();pred=calibrated.predict_proba(Xt)[:,1];elapsed=time.perf_counter()-t
        scores[name]={**metrics(tests,pred.tolist()),"cv_average_precision":float(search.best_score_),"parameters":search.best_params_,"inference_ms_total":elapsed*1000}
        fitted[name]=calibrated
    # Choose by grouped CV, not held-out results.
    winner=max(scores,key=lambda name:scores[name]["cv_average_precision"])
    for method,key in [("heuristic","heuristic"),("longest","candidate_ms"),("delta","total_ms_delta")]:
        hs=[]
        for g in tests:
            vals=[max(0,r[key]) for r in g["features"]];total=sum(vals)
            hs.extend(v/total if total else 1/len(vals) for v in vals)
        scores[method]=metrics(tests,hs)
    model=fitted[winner];importance=permutation_importance(model,Xt,yt,n_repeats=4,random_state=42,scoring="average_precision")
    result={"selected":winner,"train_groups":len(train_groups),"test_groups":len(tests),"holdout":"all high-severity and multi-fault/control scenarios",
            "metrics":scores,"importance":dict(zip(FEATURES+CANDIDATES,importance.importances_mean.tolist())),
            "train_scenarios":sorted(set(G)),"test_scenarios":sorted(set(Gt)),"note":"Lab-only results; not production generalization."}
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    joblib.dump({"model":model,"columns":FEATURES,"min":X.min(0),"max":X.max(0)},out/"model.joblib")
    (out/"evaluation.json").write_text(dump(result))
    return result
def predict(rows,model_path):
    if not Path(model_path).is_file():return None,"no trained local model; heuristic fallback"
    model=joblib.load(model_path);X=matrix(rows)
    if np.any((X<model["min"]-np.maximum(abs(model["min"]),1)*.5)|(X>model["max"]+np.maximum(abs(model["max"]),1)*.5)):
        return None,"out-of-distribution features; heuristic fallback"
    prob=model["model"].predict_proba(X)[:,1].tolist()
    if max(prob)<.55:return None,"low confidence; heuristic fallback"
    return sorted([dict(r,ml_score=p) for r,p in zip(rows,prob)],key=lambda r:r["ml_score"],reverse=True),"calibrated lab model"
