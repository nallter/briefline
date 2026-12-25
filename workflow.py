"""Transactional project state, agent dependency graph, and human approval."""
import json
import time
import pipeline
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import date, datetime, timezone
from threading import BoundedSemaphore

import engine
import provider

NAMES = {"strategy":"内容策划", "copy":"平台文案", "story":"视频分镜", "design":"视觉设计", "review":"交叉审校"}
CREATORS = ("copy", "story", "design")
PHASES = (("strategy",), CREATORS, ("review",))
SAMPLE = dict(title="把春天装进口袋", scene="产品种草", brand="山野来信",
              audience="喜欢逛市集、写手账的年轻人", goal="邀请大家到市集体验手工盖章",
              facts="春日植物印章套装，内含银杏、蕨叶、野花三枚木质印章。\n周末在湖畔创意市集设有体验摊位，可自带手账试印。",
              tone="自然松弛", channels=["小红书", "抖音"], duration=30, avoid="最低价、限量抢购",repair=False,
              knowledge="市集体验说明｜湖畔创意市集的手账体验摊位提供试印纸，也可自带手账。\n"
                        "印章材质卡｜春日植物印章套装含银杏、蕨叶、野花三枚木质印章。\n"
                        "影像授权说明｜市集拍摄只展示手部，入镜前须取得参与者同意。\n"
                        "其他项目｜夏季展览的预约入口将另行公布。")
LIMITS = {"title":60,"brand":80,"audience":200,"goal":300,"facts":4000,"avoid":500}
POOL = ThreadPoolExecutor(max_workers=3,thread_name_prefix="project")
CAPACITY = BoundedSemaphore(12)

class Error(Exception):
    def __init__(self,status,message):
        self.status,self.message = status,message
        super().__init__(message)

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def dump(o):
    return json.dumps(o,ensure_ascii=False)

def valid(cond,msg="参数不正确",status=400):
    if not cond:
        raise Error(status,msg)

def clean(s,n,optional=False):
    valid(isinstance(s,str) and (optional or s.strip()) and len(s)<=n and "\0" not in s,
          f"请检查必填项，字段最多 {n} 个字符。")
    try:
        s.encode("utf-8")
    except UnicodeEncodeError:
        raise Error(400,"文字编码无效")
    return s.strip()

def validate(b):
    valid(isinstance(b,dict))
    out = {k:clean(b.get(k,""),n,k=="avoid") for k,n in LIMITS.items()}
    for k,opts in dict(scene=["品牌推广","活动宣传","产品种草","直播预热"],
                       tone=["自然松弛","专业简洁","活泼轻快","温暖叙事"],duration=[15,30,60]).items():
        valid(b.get(k) in opts and (k!="duration" or type(b[k]) is int))
        out[k]=b[k]
    ch=b.get("channels")
    valid(isinstance(ch,list) and 1<=len(ch)<=4 and all(x in ["小红书","抖音","微信公众号","视频号"] for x in ch)
          and len(set(ch))==len(ch),"请至少选择一个平台")
    out["knowledge"]=clean(b.get("knowledge",""),24000,True)
    valid(isinstance(b.get("repair",False),bool))
    out["repair"]=b.get("repair",False)
    out["channels"]=ch
    return out

def fresh(brief,mode,sample=False):
    return dict(brief=brief,mode=mode,sample=sample,artifacts={},flags=[],error="",
                trace={},run={},steps={k:"waiting" for k in NAMES},state="draft",revision=0,version=0)

def project_data(raw):
    # Older projects and immutable snapshots predate the operations fields.
    return {"owner": "", "due": "", "priority": "normal",
            "deliveredAt": "", "deliveryNote": "", **json.loads(raw)}


def schedule(body, actor, existing=None):
    """Keep operational data separate from the brief sent to content agents."""
    prior = existing or {}
    owner = clean(body.get("owner", prior.get("owner", "")), 40, True) or actor
    valid(owner.isprintable(), "负责人不能包含换行或控制字符")
    due = body.get("due", prior.get("due", ""))
    valid(isinstance(due, str), "交付日期须为 YYYY-MM-DD")
    if due:
        try:
            # Newer Python versions accept extra ISO formats. Store one canonical form.
            valid(len(due) == 10 and date.fromisoformat(due).isoformat() == due,
                  "交付日期须为 YYYY-MM-DD")
        except ValueError:
            raise Error(400, "交付日期无效，请检查年月日") from None
    priority = body.get("priority", prior.get("priority", "normal"))
    valid(priority in ("normal", "high"), "优先级无效")
    return dict(owner=owner, due=due, priority=priority)


def schedule_summary(p):
    urgency = "加急" if p["priority"] == "high" else "常规"
    return f'负责人 {p["owner"]} · 交付日期 {p["due"] or "未定"} · {urgency}'


def read(db,pid):
    row=db.execute("SELECT data FROM projects WHERE id=?",(pid,)).fetchone()
    valid(row,"未找到项目",404)
    return project_data(row[0])

def save(db,p,actor,msg="",snapshot=False):
    if "id" not in p:
        p["id"]=db.execute("INSERT INTO projects(data) VALUES ('{}')").lastrowid
        p.setdefault("owner", actor)
        p.setdefault("due", "")
        p.setdefault("priority", "normal")
        p.update(deliveredAt="", deliveryNote="")
    p["revision"]+=1
    p["updated"]=now()
    if snapshot:
        p["version"]+=1
        db.execute("INSERT INTO versions VALUES (?,?,?,?,?)",
                   (p["id"],p["version"],actor,p["updated"],dump(p)))
    db.execute("UPDATE projects SET data=? WHERE id=?",(dump(p),p["id"]))
    if msg:
        db.execute("INSERT INTO events(project,actor,at,message) VALUES (?,?,?,?)",
                   (p["id"],actor,p["updated"],msg))
    return p

def init(db, demo=True):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY,data TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,project INTEGER,actor TEXT,at TEXT,message TEXT);
    CREATE INDEX IF NOT EXISTS by_project ON events(project,id);
    CREATE TABLE IF NOT EXISTS versions(project INTEGER,version INTEGER,actor TEXT,at TEXT,data TEXT,
      PRIMARY KEY(project,version));
    """)
    with db:
        db.execute("BEGIN IMMEDIATE")
        for row in db.execute("SELECT data FROM projects").fetchall():
            p=project_data(row[0])
            if p["state"]=="running":
                fail(db,p,"服务曾重启，请重新生成。")
        if demo and not db.execute("SELECT 1 FROM projects").fetchone():
            p=fresh(SAMPLE,"rules",True)
            start=time.perf_counter()
            p["run"]={"nodes":list(NAMES),"sample":True}
            for k in NAMES:
                p["artifacts"][k],p["trace"][k]=pipeline.execute(k,SAMPLE,"rules",context(k,p["artifacts"]))
                if not p["artifacts"][k]:
                    raise RuntimeError("示例初始化失败，请检查岗位生成器")
                p["steps"][k]="done"
            p["state"]="ready"
            pipeline.finalize(p,start)
            save(db,p,"系统","从虚构品牌需求生成示例 · 仅用于体验",True)

def context(k,art):
    if k=="strategy":
        return {}
    if k in CREATORS:
        return {"strategy":art["strategy"]}
    return {x:art[x] for x in NAMES if x!="review"}

def fail(db,p,msg):
    p.update(state="failed",error=msg)
    for k,v in p["steps"].items():
        if v=="running":
            p["steps"][k]="failed"
    save(db,p,"系统",msg)

def worker(filename,p,actor,target,note,previous):
    """Commit intermediate progress in short transactions. No DB lock across model calls."""
    try:
        with closing(sqlite3.connect(filename,timeout=15)) as db:
            start=time.perf_counter()
            try:
                for phase in PHASES:
                    jobs=[k for k in phase if p["steps"][k]=="waiting"]
                    if not jobs:
                        continue
                    if "review" in jobs:
                        p["flags"]=engine.check(p["brief"],p["artifacts"])
                    for k in jobs:
                        p["steps"][k]="running"
                    with db:
                        save(db,p,"系统","启动"+"、".join(NAMES[k] for k in jobs))
                    with ThreadPoolExecutor(max_workers=len(jobs)) as group:
                        tasks={group.submit(pipeline.execute,k,p["brief"],p["mode"],context(k,p["artifacts"]),
                                            note if k==target else "",previous if k==target else ""):k for k in jobs}
                        errors=[]
                        for f in as_completed(tasks):
                            k=tasks[f]
                            text,record=f.result()
                            p["trace"][k]=record
                            if record.get("error"):
                                errors.append(NAMES[k]+"："+record["error"])
                                p["steps"][k]="failed"
                                continue
                            p["artifacts"][k]=text
                            p["steps"][k]="done"
                            with db:
                                save(db,p,NAMES[k],"完成"+NAMES[k])
                        if errors:
                            raise RuntimeError("；".join(errors))
                p["state"]="ready"
                pipeline.finalize(p,start)
                with db:
                    save(db,p,actor,"协作完成，等待提交审核",True)
            except Exception as e:
                pipeline.finalize(p,start)
                with db:
                    fail(db,p,("生成失败："+str(e)) if isinstance(e,RuntimeError) else "生成失败，请检查输入和服务配置。")
    finally:
        CAPACITY.release()

def brief_info(p):
    info={k:p[k] for k in ("id","updated","version","state","sample","mode","revision")}
    info.update(owner=p.get("owner",""), due=p.get("due",""), priority=p.get("priority","normal"),
                deliveredAt=p.get("deliveredAt",""), deliveryNote=p.get("deliveryNote",""))
    info["brief"]={k:p["brief"][k] for k in ("title","brand","scene","channels")}
    return info

def handle(db,method,path,body,user):
    actor=user["name"]
    editor=user["role"] in ("admin","editor")
    reviewer=user["role"] in ("admin","reviewer")
    if path=="/api/benchmarks" and method in ("GET","POST"):
        if method=="POST":
            pipeline.benchmarks.cache_clear()
        return pipeline.benchmarks()
    if method=="GET" and path=="/api/prompts":
        return {k:provider.prompt_info(k) for k in NAMES}
    parts=path.strip("/").split("/")
    valid(parts[:2]==["api","projects"],"未找到接口",404)
    if method=="GET":
        if len(parts)==2:
            items=[brief_info(json.loads(r[0])) for r in db.execute("SELECT data FROM projects ORDER BY id DESC")]
            return {"projects":sorted(items,key=lambda p:p["updated"],reverse=True)}
        valid(parts[2].isdecimal() and len(parts[2])<15)
        pid=int(parts[2])
        if len(parts)==3:
            p=read(db,pid)
            events=db.execute("SELECT actor,at,message FROM events WHERE project=? ORDER BY id DESC LIMIT 120",(pid,))
            p["events"]=[dict(r) for r in events]
            versions=db.execute("SELECT version,actor,at FROM versions WHERE project=? ORDER BY version DESC",(pid,))
            p["versions"]=[dict(r) for r in versions]
            return p
        valid(len(parts)==5 and parts[3]=="versions" and parts[4].isdecimal() and len(parts[4])<15)
        row=db.execute("SELECT data FROM versions WHERE project=? AND version=?",(pid,int(parts[4]))).fetchone()
        valid(row,"版本不存在",404)
        return project_data(row[0])
    valid(method=="POST" and isinstance(body,dict),"请求格式不正确",400)
    if len(parts)==4 and parts[3]=="lookup":
        valid(parts[2].isdecimal() and len(parts[2])<15)
        project=read(db,int(parts[2]))
        valid(project["revision"]==body.get("revision"),"项目已更新，请刷新后重试。",409)
        k=body.get("agent")
        valid(isinstance(k,str) and k in NAMES)
        q=clean(body.get("query"),300)
        brief=dict(title=q,knowledge=project["brief"].get("knowledge",""))
        return dict(hits=pipeline.retrieval.retrieve(brief,k))
    job=None
    with db:
        db.execute("BEGIN IMMEDIATE")
        if len(parts)==2:
            valid(editor,"需要编辑权限",403)
            mode=body.get("mode","rules")
            valid(mode in ("rules","model"))
            p=fresh(validate(body.get("brief")),mode)
            p.update(schedule(body, actor))
            save(db,p,actor,"创建项目 · "+schedule_summary(p))
            return {"id":p["id"]}
        valid(len(parts)==4 and parts[2].isdecimal() and len(parts[2])<15)
        p=read(db,int(parts[2]))
        action=parts[3]
        valid(type(body.get("revision")) is int and p["revision"]==body.get("revision"),"项目已更新，请刷新后重试。",409)
        state=p["state"]
        valid(state!="running","正在生成，请稍候。",409)
        # Discussion remains available after handoff. Reversing a recorded
        # delivery is a separate administrative action with a mandatory reason.
        if action == "comment":
            note = clean(body.get("note"), 1000)
            save(db, p, actor, "留言 · " + note)
            return {"id": p["id"]}
        if action == "undo-delivery":
            valid(user["role"] == "admin", "仅管理员可以撤销交付登记", 403)
            valid(p["deliveredAt"], "该项目尚未登记交付", 409)
            note = clean(body.get("note"), 300)
            p.update(deliveredAt="", deliveryNote="")
            save(db, p, actor, "撤销交付登记 · " + note)
            return {"id": p["id"]}
        valid(not p["deliveredAt"], "项目已交付，修改前请管理员撤销交付登记。", 409)
        if action in ("schedule", "deliver"):
            valid(editor, "需要编辑权限", 403)
            if action == "schedule":
                p.update(schedule(body, actor, p))
                save(db, p, actor, "更新排期 · " + schedule_summary(p))
            else:
                valid(state == "approved", "请先完成审核，再登记交付。", 409)
                note = clean(body.get("note"), 300)
                p.update(deliveredAt=now(), deliveryNote=note)
                save(db, p, actor, f'登记交付 · V{p["version"]} · {note}')
            return {"id": p["id"]}
        if action in ("approve","return"):
            valid(reviewer,"需要审稿权限",403)
            valid(state=="pending","项目尚未送审",409)
            comment=clean(body.get("comment",""),1000,action=="approve")
            if action=="approve":
                valid(not p["flags"] or body.get("ack") is True,"请确认已人工核实全部风险项")
                p["state"]="approved"
                save(db,p,actor,"审核通过"+("，已确认风险项" if p["flags"] else "")+"。"+comment)
            else:
                p["state"]="returned"
                p["reason"]=comment
                save(db,p,actor,"退回修改："+comment)
        else:
            valid(editor,"需要编辑权限",403)
            if action=="reopen":
                valid(state in ("pending","approved"),"无法撤回",409)
                p["state"]="ready"
                save(db,p,actor,"撤回审核，重新开放编辑")
            elif action=="submit":
                valid(state in ("ready","returned") and len(p["artifacts"])==5,"请先完成全部生成",409)
                p["state"]="pending"
                p.pop("reason",None)
                save(db,p,actor,"提交审核 · V"+str(p["version"]))
            else:
                valid(state not in ("pending","approved"),"请先撤回审核",409)
                if action=="brief":
                    b=validate(body.get("brief"))
                    mode=body.get("mode")
                    valid(mode in ("rules","model"))
                    if b!=p["brief"] or mode!=p["mode"]:
                        p.update({k:v for k,v in fresh(b,mode,p["sample"]).items() if k not in ("revision","version")})
                        save(db,p,actor,"修改需求，旧成果保留在版本历史中")
                elif action in ("run","edit"):
                    valid(p["mode"]=="rules" or provider.status()["configured"],"服务端尚未配置模型")
                    k=body.get("target","strategy")
                    valid(isinstance(k,str) and k in NAMES)
                    valid(k=="strategy" or k in p["artifacts"],"请先运行全部流程")
                    note=clean(body.get("feedback",""),1000,True)
                    manual=action=="edit"
                    if manual:
                        valid(k in p["artifacts"] and k!="review","不能编辑审校意见")
                        p["artifacts"][k]=clean(body.get("text"),20000)
                    p.setdefault("trace",{})
                    if manual:
                        p["trace"][k]=pipeline.human(k,p["brief"],p["artifacts"][k])
                    previous=p["artifacts"].get(k,"")
                    affected=set(NAMES if k=="strategy" else [k,"review"])
                    if manual:
                        affected.remove(k)
                    valid(CAPACITY.acquire(blocking=False),"队列已满，请稍后重试",429)
                    try:
                        for name in NAMES:
                            if name in affected or name not in p["artifacts"]:
                                p["artifacts"].pop(name,None)
                                p["trace"].pop(name,None)
                                p["steps"][name]="waiting"
                            else:
                                p["steps"][name]="done"
                        p["run"]={"nodes":[n for n in NAMES if p["steps"][n]=="waiting"],"manual":k if manual else ""}
                        p.update(state="running",error="",flags=[])
                        save(db,p,actor,("手动修订" if manual else "发起生成 · ")+NAMES[k]+("："+note if note else ""))
                        filename=db.execute("PRAGMA database_list").fetchone()[2]
                        job=(filename,p,actor,k,note,previous)
                        db.commit()
                    except Exception:
                        CAPACITY.release()
                        raise
                else:
                    raise Error(404,"操作不存在")
    if job:
        POOL.submit(worker,*job)
    return {"id":p["id"]}
