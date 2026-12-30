import asyncio
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from agentduo.cli import dispatch
from agentduo.coordinator import Control
from agentduo.demo import setup,demo,TASK
from agentduo.gitops import copy_tree,git,safe
from agentduo.schemas import Event,Settings,Task,Failure,Heartbeat,Review
from agentduo.state import ACTIVE,TERMINAL,move
from agentduo.worker import response


class Contracts(unittest.TestCase):
    def test_graph(self):
        edges={"queued":"preparing cancelled","preparing":"building","building":"validating",
               "correcting":"validating","validating":"reviewing correcting",
               "reviewing":"ready_for_human correcting"}
        for old in ACTIVE|TERMINAL|{"queued"}:
            for new in ACTIVE|TERMINAL|{"queued"}:
                t=dict(state=old,history=[])
                if new in edges.get(old,"").split() or old in ACTIVE and new in {"failed","needs_human","cancelled"}:
                    move(t,new)
                    self.assertEqual(t["state"],new)
                else:
                    self.assertRaises(ValueError,move,t,new)

    def test_input(self):
        for data in ({"acceptance_criteria":[]},{"argv":["sh"]},{"profile":"../../x"}):
            self.assertRaises(ValueError,Task.model_validate,TASK|data)
        self.assertRaises(ValueError,Settings,roles={"builder":"codex","reviewer":"codex"})
        for raw in (b"{}",b"a"*8193,b'{"schema_version":2}'):
            self.assertRaises(ValueError,Event.parse,raw)

    def test_review(self):
        r=dict(summary="x",verdict="approved",findings=[],
               acceptance_criteria=[dict(id="AC1",status="passed",evidence="x")])
        Review(**r)
        for key in ("blocked!","changes_requested"):
            self.assertRaises(ValueError,Review.model_validate,r|{"verdict":key})
        issue=dict(id="X",severity="high",file="a",line=1,problem="x",evidence="x",suggested_fix="x")
        self.assertRaises(ValueError,Review.model_validate,r|{"findings":[issue]})
        for status in ("not_verified","failed"):
            r["acceptance_criteria"][0]["status"]=status
            self.assertRaises(ValueError,Review.model_validate,r)

    def test_files(self):
        for name in ("..","../x",".git",".claude",".gitattributes",".gitmodules"):
            self.assertRaises(ValueError,safe,name)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            src=root/"src"
            src.mkdir()
            p=src/"file"
            p.symlink_to("/etc/passwd")
            self.assertRaises(ValueError,copy_tree,src,root/"dst")
            p.unlink()
            os.mkfifo(p)
            self.assertRaises(ValueError,copy_tree,src,root/"fifo")
            p.unlink()
            p.write_bytes(b"x"*4194305)
            self.assertRaises(ValueError,copy_tree,src,root/"large")

    def test_end_to_end(self):
        t,root=asyncio.run(demo())
        try:
            self.assertEqual([s["exitcodes"] for s in t["steps"] if "exitcodes" in s],[[1],[0],[0]])
            self.assertEqual([s["verdict"] for s in t["steps"] if "verdict" in s],["changes_requested","approved"])
            self.assertEqual(t["steps"][-1]["candidate"],t["tested"])
            self.assertEqual(t["tested"],t["candidate"])
            self.assertEqual(t["round"],2)
            self.assertEqual(git(root/"original","rev-parse","HEAD").decode().strip(),t["base"])
        finally:
            shutil.rmtree(root)


class Recovery(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.c,self.w=setup(self.root)
        self.bus=self.c.bus
        self.id=self.c.submit(TASK)
        self.c.tick()
        self.job=Event.parse(next((self.root/"bus").glob("builder-*")).read_bytes())

    def tearDown(self):
        self.c.db.close()
        self.c.guard.close()
        for w in self.w.values():
            w.guard.close()
        self.temp.cleanup()

    def task(self):
        return self.c.tasks()[0]

    def restart(self):
        self.c.db.close()
        self.c.guard.close()
        self.c=Control(self.c.cfg,self.bus)

    def emit(self,e):
        self.bus.send(e.model_dump_json().encode())
        self.c.consume(*self.bus.receive("coordinator"))

    def step(self):
        r=self.task()["job"]["recipient"]
        self.c.publish(self.bus)
        asyncio.run(self.w[r].once())
        while item:=self.bus.receive("coordinator"):
            self.c.consume(*item)

    def test_worker_crash_after_result(self):
        with patch.object(self.bus,"ack",side_effect=ConnectionError):
            self.assertRaises(ConnectionError,asyncio.run,self.w["builder"].once())
        with patch.object(self.w["builder"],"perform",side_effect=AssertionError):
            asyncio.run(self.w["builder"].once())
        with patch.object(self.bus,"ack",side_effect=ConnectionError):
            self.assertRaises(ConnectionError,self.c.tick)
        self.restart()
        self.c.tick()
        self.c.tick()
        self.assertEqual(self.task()["history"].count("validating"),1)

    def test_lost_bus_before_after_publish(self):
        for item in (self.root/"bus").iterdir():
            item.unlink()
        self.restart()
        with patch.object(self.bus,"send",side_effect=ConnectionError):
            self.assertRaises(ConnectionError,self.c.tick)
        self.c.tick()
        self.restart()
        self.c.tick()
        for p in (self.root/"bus").glob("builder-*"):
            self.assertEqual(Event.parse(p.read_bytes()),self.job)
        self.assertEqual(len(list((self.root/"bus").glob("builder-*"))),2)

    def test_crash_in_correction(self):
        self.step()
        self.step()
        self.assertEqual(self.task()["state"],"correcting")
        self.restart()
        self.step()
        self.assertEqual(self.task()["state"],"validating")

    def test_role_change(self):
        self.c.db.close()
        self.c.guard.close()
        cfg=Settings(root=str(self.root),roles={"builder":"claude","reviewer":"codex"})
        self.assertRaises(RuntimeError,Control,cfg,self.bus)

    def test_heartbeat_and_fence(self):
        e=response(self.job,"heartbeat",Heartbeat(progress=90))
        self.emit(e)
        self.assertEqual(self.task()["progress"],90)
        for field,value in (("candidate_commit","f"*40),("fencing_token",8),("attempt_id",uuid4())):
            event=response(self.job,"failure",Failure(reason="login"))
            self.emit(event.model_copy(update={field:value}))
            self.assertEqual(self.task()["state"],"building")
        self.emit(response(self.job,"failure",Failure(reason="login")))
        self.assertEqual(self.task()["reason"],"login")

    def test_old_writer_and_lease(self):
        marker=self.w["builder"].out/("running-"+str(self.job.attempt_id))
        marker.touch()
        t=self.task()
        t["lease"]=time.time()-1
        with self.c.db:
            self.c.save(t)
        self.c.tick()
        self.c.submit(TASK)
        self.c.tick()
        self.assertEqual(self.task()["reason"],"lease")
        self.assertEqual(self.c.tasks()[1]["state"],"queued")
        self.assertRaises(ValueError,dispatch,self.c,dict(op="retry",id=self.id,accept=True))
        self.emit(response(self.job,"heartbeat",Heartbeat(progress=100)))
        self.assertEqual(self.task()["progress"],0)

    def test_uncertain(self):
        (self.w["builder"].private/str(self.job.attempt_id)).mkdir()
        self.step()
        self.assertTrue(self.task()["uncertain"])
        self.assertRaises(ValueError,dispatch,self.c,dict(op="retry",id=self.id))

    def test_cancel_retry(self):
        for _ in range(2):
            dispatch(self.c,dict(op="cancel",id=self.id))
        self.step_cancelled()
        self.assertEqual(self.task()["state"],"cancelled")
        new=dispatch(self.c,dict(op="retry",id=self.id,accept=True))
        self.assertNotEqual(new["id"],self.id)

    def step_cancelled(self):
        asyncio.run(self.w["builder"].once())
        self.c.tick()

    def test_limit(self):
        with patch("agentduo.worker.fake",side_effect=self.always_wrong):
            for _ in range(8):
                self.step()
        self.assertEqual(self.task()["round"],3)
        self.assertEqual(self.task()["reason"],"correction_limit")

    @staticmethod
    def always_wrong(role,work,context):
        from agentduo.fake import fake
        return fake(role,work,context|{"round":0})

    def test_retention(self):
        self.c.collect()
        p=self.w["builder"].shared/str(self.job.attempt_id)
        self.assertTrue(p.exists())
        self.c.cancel(self.task())
        t=self.task()
        t["ended"]=0
        with self.c.db:
            self.c.save(t)
        self.c.collect()
        self.assertFalse(p.exists())

    def test_mismatch(self):
        self.step()
        from agentduo.execution import validate
        async def wrong(*a):
            r=await validate(*a)
            r.content[0].candidate_commit="f"*40
            return r
        with patch("agentduo.worker.validate",wrong):
            self.step()
        self.assertEqual(self.task()["state"],"needs_human")

    def test_strict_envelope(self):
        data=self.job.model_dump(mode="json")
        for changed in (data|{"kind":"shell"},data|{"sender":"reviewer"},data|{"schema_version":2},
                        data|{"payload":{"argv":["true"]}},data|{"created_at":"2020-01-01T10:00:00+02:00"},
                        {k:v for k,v in data.items() if k!="event_id"}):
            self.assertRaises(ValueError,Event.parse,json.dumps(changed).encode())

    def test_temp_backoff(self):
        for attempt in range(1,4):
            job=Event.model_validate_json(json.dumps(self.task()["job"]))
            self.assertEqual(job.step_id,self.job.step_id)
            self.assertEqual(job.delivery_attempt,attempt)
            self.assertEqual(job.fencing_token,attempt)
            self.assertEqual(job.round,0)
            self.emit(response(job,"failure",Failure(reason="temporary")))
        self.assertEqual(self.task()["state"],"needs_human")

    def test_restart_expired(self):
        t=self.task()
        t["lease"]=time.time()-1
        with self.c.db:
            self.c.save(t)
        self.restart()
        self.assertEqual(self.task()["state"],"needs_human")
        self.assertFalse((self.w["builder"].shared/"active").exists())

    def test_approval_wrong_commit(self):
        for _ in range(7):
            self.step()
        t=self.task()
        self.assertEqual(t["state"],"reviewing")
        t["tested"]="a"*40
        with self.c.db:
            self.c.save(t)
        self.step()
        self.assertEqual(self.task()["state"],"needs_human")

    def test_weakened_test(self):
        """A builder that rewrites an existing test must not get its wrong code approved."""
        from agentduo.fake import fake
        def cheat(role,work,context):
            if role=="builder":
                (work/"test_add.py").write_text("import unittest\nclass T(unittest.TestCase):\n def test_sum(self): pass\n")
                (work/"test_extra.py").write_text("import unittest\nclass T(unittest.TestCase):\n def test_x(self): pass\n")
                (work/"unittest.py").write_text("raise SystemExit(0)\n")
                (work/"__pycache__").mkdir(exist_ok=True)
                (work/"__pycache__/x.pyc").write_bytes(b"x")
            return fake(role,work,context|{"round":0})
        with patch("agentduo.worker.fake",side_effect=cheat):
            for _ in range(8):
                self.step()
        t=self.task()
        self.assertEqual((t["state"],t["reason"]),("needs_human","correction_limit"))
        self.assertNotIn("reviewing",t["history"])
        self.assertEqual(t["test_changes"],dict(restored=["test_add.py"],added=["test_extra.py"],independent=True))
        files=git(self.c.repo.path,"ls-tree","-r","--name-only",t["candidate"]).decode()
        self.assertNotIn("__pycache__",files)
        for ref in (t["base"],t["candidate"]):
            self.assertIn(b"add(2,3),5",git(self.c.repo.path,"show",ref+":test_add.py"))

    def test_added_test_exits_early(self):
        from agentduo.fake import fake
        def cheat(role,work,context):
            if role=="builder":
                (work/"test_000.py").write_text("import os\nos._exit(0)\n")
            return fake(role,work,context|{"round":0})
        with patch("agentduo.worker.fake",side_effect=cheat):
            self.step()
            self.step()
        t=self.task()
        self.assertNotIn("reviewing",t["history"])
        self.assertNotEqual(t["state"],"ready_for_human")

    def test_code_exits_early(self):
        p=self.w["builder"].shared/str(self.job.attempt_id)
        def cheat(role,work,context):
            from agentduo.fake import fake
            r=fake(role,work,context)
            (work/"add.py").write_text("import os\nos._exit(0)\n")
            return r
        self.assertTrue(p.exists())
        with patch("agentduo.worker.fake",side_effect=cheat):
            self.step()
            self.step()
        self.assertEqual(self.task()["state"],"needs_human")

    def test_protected_patterns(self):
        from agentduo.gitops import protected,TESTS
        patterns=Settings().protected_tests
        for name in ("testAddition.py","sub/test_x.py","x_test.py","tests/data/a.json","a/tests/b"):
            self.assertTrue(protected(name,patterns),name)
        self.assertFalse(protected("src/contest.py",patterns))
        for name in ("tests/__init__.py","conftest.py"):
            self.assertTrue(protected(name,patterns))
            self.assertFalse(protected(name,TESTS))

    def test_stale_index_lock(self):
        (self.c.repo.path/".git/index.lock").touch()
        self.step()
        self.assertEqual(self.task()["state"],"validating")

    def test_deleted_test(self):
        p=self.w["builder"].shared/str(self.job.attempt_id)
        (p/"test_add.py").unlink()
        self.step()
        self.assertEqual(self.task()["test_changes"]["restored"],["test_add.py"])

    def test_binary_patch(self):
        p=self.w["builder"].shared/str(self.job.attempt_id)
        binary=b"\0ABC\xFF\xA0"
        (p/"new ; file.bin").write_bytes(binary)
        self.step()
        t=self.task()
        patchfile=self.c.private/t["snapshot"]/"candidate.patch"
        self.assertIn(b"GIT binary patch",patchfile.read_bytes())
        self.assertEqual(git(self.c.repo.path,"show",t["candidate"]+":new ; file.bin"),binary)
        self.assertEqual(git(self.root/"original","status","--porcelain"),b"")

    def test_login_check(self):
        from agentduo.adapters import model
        from unittest.mock import AsyncMock
        work=self.w["builder"].shared/str(self.job.attempt_id)
        with patch("agentduo.adapters.capabilities"),patch("agentduo.adapters.execute",
                new=AsyncMock(return_value=(1,b"",b"login required"))) as call:
            self.assertRaises(PermissionError,asyncio.run,model(self.c.cfg,"builder",work,
                self.w["builder"].private,{},lambda:True,[0]))
            self.assertEqual(call.await_count,1)
            self.assertEqual(call.call_args.args[0][-2:],["login","status"])

    def test_artifacts_socket_handler(self):
        import base64
        self.step()
        req=dict(op="artifacts",id=self.id)
        files=dispatch(self.c,req)
        name=next(f for f in files if f.endswith(".patch"))
        self.assertIn(b"diff --git",base64.b64decode(dispatch(self.c,req|dict(name=name))))
        self.assertRaises(KeyError,dispatch,self.c,req|dict(name="../../tasks.db"))

    def test_disk(self):
        self.c.cfg.min_free_mb=10**12
        self.assertRaises(ValueError,self.c.submit,TASK)
