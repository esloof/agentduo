import subprocess
import json
import random
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID,uuid4

from .gitops import Repo
from .schemas import Settings,Event,Request,Report,Build,Review,Task
from .state import ACTIVE,TERMINAL,move
from .storage import Store,atomic,get,put,lock

ROLES={"building":"builder","correcting":"builder","reviewing":"reviewer","validating":"validator"}
KINDS={"builder":"build","reviewer":"review","validator":"validation"}


def utc(t):
    return datetime.fromtimestamp(t,timezone.utc)


class Control(Store):
    def __init__(self,cfg: Settings,bus):
        self.cfg,self.bus=cfg,bus
        self.root=Path(cfg.root)
        self.private=self.root/"control"
        self.guard=lock(self.private/"control.lock")
        super().__init__(self.private/"tasks.db")
        self.repo=Repo(self.root)
        self.shared=self.root/"exchange"
        self.last_gc=0
        for t in self.tasks():
            if t["state"] in ACTIVE and t["settings"]!=cfg.model_dump():
                self.db.close()
                self.guard.close()
                raise RuntimeError("active configuration locked")
        with self.db:
            for task in self.tasks():
                self.expire(task)
            self.db.execute("UPDATE outbox SET sent=0")
        self.reconcile()

    def reconcile(self):
        active=next((t for t in self.tasks() if t["state"] in ACTIVE),None)
        for role in KINDS:
            ticket=self.shared/role/"active"
            if active and active["job"]["recipient"]==role:
                raw=Event.model_validate_json(json.dumps(active["job"])).model_dump_json().encode()
                if not ticket.exists() or ticket.read_bytes()!=raw or time.time()-ticket.stat().st_mtime>self.cfg.heartbeat_interval_seconds:
                    atomic(ticket,raw,0o640)
            else:
                ticket.unlink(missing_ok=True)

    def running(self):
        # Fail closed if a role directory is unexpectedly inaccessible.
        return [entry for role in KINDS for entry in (self.shared/role/"out").iterdir()
                if entry.name.startswith("running-")]

    def space(self):
        if shutil.disk_usage(self.root).free < self.cfg.min_free_mb*1048576:
            raise ValueError("disk watermark")

    def submit(self,data: dict,prior: str | None=None) -> str:
        self.space()
        task=Task.model_validate(data)
        t=dict(id=str(uuid4()),task=task.model_dump(),state="queued",history=["queued"],
               base=self.repo.base(),candidate=None,round=0,fence=0,checks=[],steps=[],
               prior=prior,known_usd=0.,unknown=False,reason=None,uncertain=False)
        with self.db:
            self.save(t)
        return t["id"]

    def finish(self,t,state,why):
        self.clear(t)
        move(t,state)
        t.update(reason=why,ended=time.time())
        self.save(t)

    def clear(self,t):
        if t.get("job"):
            self.db.execute("DELETE FROM outbox WHERE id=?",(t["job"]["event_id"],))
            t["job"]=None

    def cancel(self,t):
        if t["state"] in TERMINAL:
            return
        with self.db:
            t["uncertain"]=t["state"] in ("building","reviewing","correcting")
            self.finish(t,"cancelled","operator")
        self.reconcile()

    def schedule(self,t: dict,state: str,feedback=None,cause: UUID | None=None,retry: Event | None=None) -> None:
        self.space()
        if state=="correcting" and not retry:
            if t["round"]>=self.cfg.max_correction_rounds:
                return self.finish(t,"needs_human","correction_limit")
            t["round"]+=1
        if not retry:
            move(t,state)
        role=ROLES[state]
        if role!="validator" and (t["known_usd"]>=self.cfg.task_soft_limit_usd or
                                  self.cfg.require_known_cost_for_usd_limit):
            return self.finish(t,"needs_human","cost_limit_or_unknown")
        folder=self.shared/role
        token=uuid4()
        self.repo.export(t["candidate"] or t["base"],folder/str(token),role=="builder")
        context=dict(task=t["task"],base=t["base"],candidate=t["candidate"],round=t["round"],
                     settings=self.cfg.model_dump(),feedback=feedback,remaining_usd=self.cfg.task_soft_limit_usd-t["known_usd"])
        if role=="validator":
            context["exclude_tests"]=self.excluded(t)
        if role=="reviewer":
            patch=(self.private/t["snapshot"]/"candidate.patch").read_bytes()
            if len(patch)>262144:
                return self.finish(t,"needs_human","diff_limit")
            context.update(diff=patch.decode(errors="replace"),checks=t["checks"],
                           test_changes=t.get("test_changes"))
        ref=put(folder,json.dumps(context).encode())
        now=time.time()
        t["fence"]+=1
        job=Event(task_id=UUID(t["id"]),step_id=retry.step_id if retry else uuid4(),attempt_id=token,
            kind=KINDS[role]+".requested",sender="coordinator",recipient=role,round=t["round"],
            delivery_attempt=retry.delivery_attempt+1 if retry else 1,fencing_token=t["fence"],
            created_at=utc(now),deadline_at=utc(min(t["deadline"],now+self.cfg.step_timeout_seconds)),
            correlation_id=UUID(t["id"]),causation_id=cause,base_commit=t["base"],
            candidate_commit=t["candidate"],payload=Request(context=ref))
        t.update(job=job.model_dump(mode="json"),lease=now+self.cfg.lease_timeout_seconds,
                 progress=0,last_progress=now)
        t["steps"].append(dict(id=str(token),role=role,adapter=self.cfg.roles.get(role),
                               candidate=t["candidate"],context=str(ref.id),fence=t["fence"]))
        self.enqueue(job)
        self.save(t)

    @staticmethod
    def excluded(t):
        """Builder-added tests to leave out of the first run, when base has tests of its own."""
        changes=t["test_changes"]
        return changes["added"] if changes["independent"] else []

    def expire(self,t):
        if t["state"] not in ACTIVE:
            return False
        now=time.time()
        if now>=min(t["lease"],datetime.fromisoformat(t["job"]["deadline_at"]).timestamp()):
            t["uncertain"]=t["job"]["recipient"]!="validator"
            self.finish(t,"needs_human","lease" if now>=t["lease"] else "deadline")
            return True
        return False

    def accept(self,t: dict,e: Event,job: Event) -> None:
        role=job.recipient
        if e.kind=="heartbeat":
            t["lease"]=max(t["lease"],min(time.time(),e.created_at.timestamp())+self.cfg.lease_timeout_seconds)
            if e.payload.progress>t["progress"]:
                t.update(progress=e.payload.progress,last_progress=time.time())
            self.save(t)
            return
        self.clear(t)
        if e.kind=="failure":
            t["uncertain"]=e.payload.reason=="uncertain"
            if t["uncertain"]:
                t["unknown"]=True
            if (e.payload.reason=="temporary" and job.delivery_attempt<=self.cfg.max_transport_retries
                and not self.running()):
                feedback=json.loads(get(self.shared/role,job.payload.context))["feedback"]
                self.schedule(t,t["state"],feedback,e.event_id,job)
                self.db.execute("UPDATE outbox SET sent=? WHERE id=?",
                    (time.time()-20+2**job.delivery_attempt+random.random(),t["job"]["event_id"]))
                return
            return self.finish(t,"needs_human",e.payload.reason)
        if self.running():
            raise ValueError("worker still active")
        raw=get(self.shared/role/"out",e.payload.report)
        report=Report.model_validate_json(raw)
        folder=self.private/str(e.attempt_id)
        folder.mkdir(mode=0o700,exist_ok=True)
        atomic(folder/"report.json",raw)
        t["steps"][-1].update(report=str(e.attempt_id),session=report.session,
                              usd=report.usd,usage=report.usage)
        if role!="validator":
            if report.usd is None:
                t["unknown"]=True
            else:
                t["known_usd"]+=report.usd
        content=report.content
        if role=="builder":
            if type(content)!=Build:
                raise ValueError()
            t["candidate"],(restored,added,independent)=self.repo.commit(self.shared/role/str(e.attempt_id),
                t["candidate"] or t["base"],t["base"],folder,
                self.cfg.protected_tests)
            earlier=t.get("test_changes",{}).get("restored",[])
            t["test_changes"]=dict(restored=sorted({*earlier,*restored}),added=added,independent=independent)
            t["steps"][-1]["restored_tests"]=restored
            t.update(snapshot=folder.name,checks=[],tested=None)
            self.schedule(t,"validating",cause=e.event_id)
        elif role=="validator":
            commands=self.cfg.commands*(2 if self.excluded(t) else 1)
            if (not isinstance(content,list) or len(content)!=len(commands) or
                any(c.candidate_commit!=t["candidate"] or c.argv[-len(cmd.argv):]!=cmd.argv
                    for c,cmd in zip(content,commands))):
                raise ValueError()
            t["checks"]=[c.model_dump() for c in content]
            failures=[c for c in t["checks"] if c["exitcode"]]
            t["steps"][-1]["exitcodes"]=[c.exitcode for c in content]
            if failures:
                self.schedule(t,"correcting",failures,e.event_id)
            else:
                t["tested"]=t["candidate"]
                self.schedule(t,"reviewing",cause=e.event_id)
        else:
            ids=[f"AC{i+1}" for i in range(len(t["task"]["acceptance_criteria"]))]
            if (not isinstance(content,Review) or t["tested"]!=t["candidate"] or
                not t["checks"] or any(c["exitcode"] or c["candidate_commit"]!=t["candidate"] for c in t["checks"])
                or [c.id for c in content.acceptance_criteria]!=ids):
                raise ValueError()
            t["steps"][-1]["verdict"]=content.verdict
            if content.verdict=="changes_requested":
                return self.schedule(t,"correcting",[f.model_dump() for f in content.findings],e.event_id)
            atomic(folder/"summary.txt",content.summary.encode())
            self.finish(t,"ready_for_human" if content.verdict=="approved" else "needs_human",content.verdict)

    def consume(self,key,raw: bytes) -> None:
        try:
            e=Event.parse(raw)
            if e.recipient!="coordinator":
                raise ValueError()
        except ValueError:
            return self.bus.dead(key)
        with self.db:
            fresh=self.db.execute("INSERT OR IGNORE INTO inbox VALUES(?)",(str(e.event_id),)).rowcount
            t=next((t for t in self.tasks() if t["id"]==str(e.task_id)),None)
            if fresh and t and t.get("job") and not self.expire(t):
                job=Event.model_validate_json(json.dumps(t["job"]))
                if (e.causation_id==job.event_id and e.sender==job.recipient and
                    all(getattr(e,k)==getattr(job,k) for k in ("attempt_id","step_id","round","fencing_token",
                        "base_commit","candidate_commit","correlation_id","delivery_attempt","deadline_at"))):
                    try:
                        self.accept(t,e,job)
                    except (ValueError,OSError,RuntimeError,KeyError,TypeError,subprocess.SubprocessError):
                        self.finish(t,"needs_human","invalid_result_or_snapshot")
        self.reconcile()
        self.bus.ack(key)

    def tick(self) -> None:
        with self.db:
            tasks=self.tasks()
            current=next((t for t in tasks if t["state"] in ACTIVE),None)
            if current:
                self.expire(current)
            elif not self.running():
                t=next((t for t in tasks if t["state"]=="queued"),None)
                if t:
                    move(t,"preparing")
                    t.update(settings=self.cfg.model_dump(),deadline=time.time()+self.cfg.task_timeout_seconds)
                    try:
                        self.schedule(t,"building")
                    except (ValueError,OSError,subprocess.SubprocessError):
                        self.finish(t,"failed","preparation")
        self.reconcile()
        self.publish(self.bus)
        if item:=self.bus.receive("coordinator"):
            self.consume(*item)
        if time.time()-self.last_gc>3600:
            self.collect()
            self.last_gc=time.time()

    def collect(self):
        for role in KINDS:
            for path in (self.shared/role).glob("retire-*"):
                if (path.parent/"out"/path.name.replace("retire-","retired-")).exists():
                    path.unlink()
        for t in self.tasks():
            if t.get("expired") or t["state"] not in TERMINAL or time.time()-t["ended"]<86400*self.cfg.retention_days:
                continue
            if self.running():
                break
            for step in t["steps"]:
                folder=self.shared/step["role"]
                atomic(folder/("retire-"+step["id"]),b"retire",0o640)
                for path in (folder/step["id"],self.private/step["id"]):
                    if path.is_dir():
                        shutil.rmtree(path)
                (folder/step["context"]).unlink(missing_ok=True)
                if step["role"]=="builder":
                    from .gitops import git
                    git(self.repo.path,"update-ref","-d","refs/agentduo/"+step["id"])
            t.update(expired=True,checks=[],task=None)
            with self.db:
                self.save(t)
