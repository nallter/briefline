"""Per-node retrieval, verification, one optional repair and observable execution."""
from functools import lru_cache
import os
import time
import math
import json

import engine
import provider
import quality
import retrieval


def elapsed(start):
    return round((time.perf_counter() - start) * 1000, 2)


def rates():
    """Optional CNY per 1M tokens. Never assume prices from a model name."""
    try:
        r = [float(os.environ["BRIEFLINE_"+side+"_PER_M"]) for side in ("INPUT", "OUTPUT")]
        if all(math.isfinite(x) and 0 <= x <= 1e9 for x in r):
            return r
    except (ValueError, KeyError):
        pass


def _check(k, brief, text, hits):
    refs = retrieval.citations(text, hits)
    issues = quality.inspect(k, brief, text, hits)
    if refs["invalid"]:
        issues.append("引用未命中本岗位资料：" + "、".join(refs["invalid"][:12]) + "。请核对或删除无依据的引文。")
    return dict(issues=issues, **refs)


def _trace(k,mode,hits):
    return dict(agent=k, mode=mode, hits=hits, attempts=[], issues=[], used=[], invalid=[],
                prompt=provider.prompt_version(k) if mode=="model" else "",
                model=provider.status().get("model","") if mode=="model" else "",
                rates=rates() if mode=="model" else None)


def human(k,b,text):
    hits=retrieval.retrieve(b,k)
    return dict(_trace(k,"manual",hits),ms=0,**_check(k,b,text,hits))


def execute(k,brief,mode,upstream,feedback="",previous=""):
    start=time.perf_counter()
    hits=retrieval.retrieve(brief,k,feedback)
    trace=_trace(k,mode,hits)
    trace["retrievalMs"]=elapsed(start)
    safe={name:v for name,v in brief.items() if name not in ("knowledge","repair")}
    source=dict(upstream)
    use_model=mode=="model"
    if use_model:
        safe["_hits"]=hits
        if previous:
            source[k]=previous
    # Only structural/citation findings trigger one optional re-generation.
    # Never replay an HTTP failure or automatically approve a draft.
    retry=bool(use_model and brief.get("repair"))
    note=feedback
    chosen=""
    for attempt in range(1+int(retry)):
        tick=time.perf_counter()
        try:
            result=(provider.generate if use_model else engine.run)(k,safe,source,note)
            if not isinstance(result,str) or not result.strip() or len(result)>20000:
                raise RuntimeError("输出为空或超过两万字符，请精简后重试。")
            result=result.strip()
            check=_check(k,brief,result,hits)
        except Exception as e:
            msg=str(e) if isinstance(e,RuntimeError) else "生成失败，请检查输入和服务配置。"
            trace["attempts"].append(dict(ms=elapsed(tick),error=msg,issues=[],**(provider.last_usage() if use_model else {"input":0,"output":0})))
            if not chosen:
                trace.update(ms=elapsed(start),error=msg)
                return "",trace
            trace["issues"].append("自动纠错调用失败，保留首稿。"+msg)
            break
        usage=provider.last_usage() if use_model else dict(input=0,output=0)
        item=dict(ms=elapsed(tick),issues=check["issues"].copy(),chars=len(result),**usage)
        trace["attempts"].append(item)
        if not chosen or len(check["issues"])<len(trace["issues"]):
            chosen=result
            trace.update(check,chosen=attempt+1)
        if not check["issues"] or not retry or attempt:
            break
        source[k]=result
        note=feedback+"\n请修复以下校验问题并返回完整稿件，保持所有已核实事实，不得编造依据。\n"+"\n".join(check["issues"])[:1500]
    trace["ms"]=elapsed(start)
    return chosen,trace


def finalize(p,started):
    # Keep reused nodes' evidence, but bill only the nodes run in this iteration.
    run=p["run"]
    nodes=[p["trace"][k] for k in run["nodes"] if k in p["trace"]]
    calls=[(a,n["rates"]) for n in nodes if n["mode"]=="model" for a in n["attempts"]]
    known=[(a,r) for a,r in calls if a.get("input") is not None and a.get("output") is not None]
    tokens=sum(a["input"]+a["output"] for a,r in known) if len(known)==len(calls) else None
    cost=None
    if tokens is not None and calls and all(r for a,r in known):
        cost=round(sum((a["input"]*r[0]+a["output"]*r[1])/1e6 for a,r in known),8)
    run.update(ms=elapsed(started),calls=len(calls),tokens=tokens,cost=cost,
               retries=sum(len(n["attempts"])>1 for n in nodes),
               fixed=sum(n.get("chosen")==2 and not n["issues"] for n in nodes))
    flags=engine.check(p["brief"],p["artifacts"])
    for k,t in p["trace"].items():
        flags.extend(f"{LABELS[k]}：{issue}" for issue in t["issues"])
    p["flags"]=list(dict.fromkeys(flags))


LABELS={"strategy":"内容策划","copy":"平台文案","story":"视频分镜","design":"视觉设计","review":"交叉审校"}


@lru_cache(maxsize=1)
def benchmarks():
    return dict(retrieval=retrieval.benchmark(),quality=quality.benchmark())


if __name__=="__main__":
    print(json.dumps(benchmarks(),ensure_ascii=False,indent=2))
