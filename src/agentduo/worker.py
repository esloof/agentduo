import asyncio
import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .execution import validate
from .fake import fake
from .schemas import Event, Failure, Heartbeat, Result
from .storage import atomic, get, put, lock


def response(job: Event,kind: str,payload: Failure | Heartbeat | Result) -> Event:
    return Event(**(job.model_dump() | dict(sender=job.recipient,recipient="coordinator",
        event_id=uuid4(),created_at=datetime.now(timezone.utc),causation_id=job.event_id,
        kind=kind,payload=payload)))


class Worker:
    def __init__(self,cfg,role,bus,mock):
        self.cfg,self.role,self.bus,self.mock=cfg,role,bus,mock
        self.private=Path(cfg.root)/role
        self.shared=Path(cfg.root)/"exchange"/role
        self.out=self.shared/"out"
        self.guard=lock(self.private/"worker.lock")

    async def perform(self,job: Event,allowed) -> Event:
        role=self.role
        token=str(job.attempt_id)
        scratch=self.private/token
        work=self.shared/token
        progress=[0]
        async def heartbeat():
            while True:
                try:
                    raw=response(job,"heartbeat",Heartbeat(progress=progress[0])).model_dump_json().encode()
                    self.bus.send(raw)
                except Exception:
                    pass
                await asyncio.sleep(self.cfg.heartbeat_interval_seconds)
        pulse=asyncio.create_task(heartbeat())
        marker=self.out/("running-"+token)
        reason="infrastructure"
        try:
            if marker.exists() or scratch.exists():
                return response(job,"failure",Failure(reason="uncertain"))
            if not allowed():
                return response(job,"failure",Failure(reason="cancelled"))
            atomic(marker,b"running",0o640)
            scratch.mkdir(mode=0o700)
            context=json.loads(get(self.shared,job.payload.context))
            if context["settings"]!=self.cfg.model_dump():
                raise ValueError("configuration mismatch")
            if role=="validator":
                report=await validate(self.cfg,work,scratch,job.candidate_commit,allowed,progress,
                                      context["exclude_tests"])
            elif self.mock:
                report=fake(role,work,context)
            else:
                from .adapters import model
                reason="uncertain"
                report=await model(self.cfg,role,work,scratch,context,allowed,progress)
            ref=put(self.out,report.model_dump_json().encode())
            return response(job,job.kind.replace("requested","result"),Result(report=ref))
        except PermissionError:
            reason="login" if reason=="uncertain" else "infrastructure"
        except InterruptedError:
            reason="cancelled" if reason!="uncertain" else reason
        except TimeoutError:
            reason="timeout" if reason!="uncertain" else reason
        except BlockingIOError:
            if reason=="infrastructure":
                reason="temporary"
        except Exception:
            pass
        finally:
            pulse.cancel()
            await asyncio.gather(pulse,return_exceptions=True)
        return response(job,"failure",Failure(reason=reason))

    def collect(self):
        # Only the coordinator writes retirement tickets after terminal retention.
        for ticket in self.shared.glob("retire-*"):
            from uuid import UUID
            token=str(UUID(ticket.name[7:]))
            if (self.out/("running-"+token)).exists():
                continue
            journal=self.private/(token+".result")
            if journal.exists():
                result=Event.parse(journal.read_bytes())
                if isinstance(result.payload,Result):
                    (self.out/str(result.payload.report.id)).unlink(missing_ok=True)
                journal.unlink()
            if (self.private/token).exists():
                shutil.rmtree(self.private/token)
            done=self.out/("retired-"+token)
            if not done.exists():
                atomic(done,b"done",0o640)
        for done in self.out.glob("retired-*"):
            if not (self.shared/done.name.replace("retired-","retire-")).exists():
                done.unlink(missing_ok=True)

    async def once(self) -> None:
        if time.time()-getattr(self,"last_gc",0)>60:
            self.collect()
            self.last_gc=time.time()
        item=self.bus.receive(self.role)
        if not item:
            return
        key,raw=item
        try:
            job=Event.parse(raw)
            if job.recipient!=self.role or not job.kind.endswith(".requested"):
                raise ValueError()
        except ValueError:
            self.bus.dead(key)
            return
        ticket=self.shared/"active"
        def allowed():
            try:
                return (ticket.read_bytes()==raw and time.time()<job.deadline_at.timestamp()
                        and time.time()-ticket.stat().st_mtime<self.cfg.lease_timeout_seconds)
            except FileNotFoundError:
                return False
        journal=self.private/(str(job.attempt_id)+".result")
        if not journal.exists() and not allowed():
            # Never let an unmatched bus job poison the real attempt journal.
            tombstone=self.private/("rejected-"+str(job.event_id))
            atomic(tombstone,response(job,"failure",Failure(reason="cancelled")).model_dump_json().encode())
            self.bus.send(tombstone.read_bytes())
            self.bus.ack(key)
            tombstone.unlink()
            return
        if not journal.exists():
            result=await self.perform(job,allowed)
            atomic(journal,result.model_dump_json().encode())
        result=Event.parse(journal.read_bytes())
        if result.causation_id!=job.event_id:
            return self.bus.dead(key)
        if not (isinstance(result.payload,Failure) and result.payload.reason=="uncertain"):
            (self.out/("running-"+str(job.attempt_id))).unlink(missing_ok=True)
        self.bus.send(journal.read_bytes())
        self.bus.ack(key)
