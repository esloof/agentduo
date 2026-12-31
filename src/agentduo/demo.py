import asyncio
import tempfile
from pathlib import Path

from .bus import FileBus
from .coordinator import Control,KINDS
from .gitops import git
from .schemas import Settings
from .worker import Worker


def setup(root):
    for name in ("control","bus",*KINDS):
        (root/name).mkdir()
    for role in KINDS:
        (root/"exchange"/role/"out").mkdir(parents=True)
    src=root/"original"
    src.mkdir()
    git(src,"init","-q")
    (src/"add.py").write_text("def add(a,b): pass\n")
    (src/"test_add.py").write_text("""import unittest
from add import add
class Tests(unittest.TestCase):
    def test_sum(self):
        self.assertEqual(add(2,3),5)
""")
    git(src,"add",".")
    git(src,"commit","-qm","base")
    cfg=Settings(root=str(root),socket=str(root/"socket"))
    bus=FileBus(root/"bus")
    ctl=Control(cfg,bus)
    ctl.repo.register(src)
    return ctl,{r:Worker(cfg,r,bus,True) for r in KINDS}


TASK=dict(title="Sum",instruction="Implement add",acceptance_criteria=["The sum is correct","Docstring"],profile="python")


async def demo():
    root=Path(tempfile.mkdtemp(prefix="agentduo-"))
    print(root)
    ctl,workers=setup(root)
    ctl.submit(TASK)
    printed=set()
    displayed=None
    for _ in range(60):
        ctl.tick()
        t=ctl.tasks()[0]
        for step in t["steps"]:
            if step["id"] not in printed and "report" in step:
                printed.add(step["id"])
                if "exitcodes" in step:
                    print("  validator exitcodes",step["exitcodes"])
                if "verdict" in step:
                    print("  review",step["verdict"])
        if not t.get("job"):
            break
        role=t["job"]["recipient"]
        if displayed!=t["job"]["attempt_id"]:
            print(t["state"],t["round"],t["candidate"])
            displayed=t["job"]["attempt_id"]
        ctl.publish(ctl.bus)
        await workers[role].once()
    print(t["state"],t["reason"],t["history"])
    print("Artifacts",root/"control")
    if t.get("snapshot"):
        print("Patch",root/"control"/t["snapshot"]/"candidate.patch")
    if t["state"]!="ready_for_human" or git(root/"original","status","--porcelain"):
        raise RuntimeError("demo failed")
    ctl.db.close()
    ctl.guard.close()
    for worker in workers.values():
        worker.guard.close()
    return t,root
