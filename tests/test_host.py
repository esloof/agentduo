"""Opt-in integration tests. Never connect to the production Redis database."""
import asyncio
import importlib.util
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from agentduo.bus import Streams
from agentduo.coordinator import Control
from agentduo.demo import setup,TASK
from agentduo.cli import request
from agentduo.schemas import Settings


@unittest.skipUnless(shutil.which("redis-server") and importlib.util.find_spec("redis"),
                     "redis-server and redis-py are missing")
class RedisIntegration(unittest.TestCase):
    def test_streams_and_loss(self):
        import redis
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            ctl,workers=setup(root)
            self.addCleanup(ctl.db.close)
            self.addCleanup(ctl.guard.close)
            for w in workers.values():
                self.addCleanup(w.guard.close)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
            ctl.cfg.port=port
            password=secrets.token_hex(32)
            config=root/"redis.conf"
            config.write_text(f'bind 127.0.0.1\nport {port}\nsave ""\nrequirepass {password}\n')
            def start():
                proc=subprocess.Popen(["redis-server",str(config)],cwd=root,stdout=subprocess.DEVNULL)
                self.addCleanup(proc.wait,5)
                self.addCleanup(proc.terminate)
                client=redis.Redis(host="127.0.0.1",port=port,password=password)
                for _ in range(100):
                    if proc.poll() is not None:
                        self.fail("redis-server refused")
                    try:
                        if client.ping():
                            return client
                    except redis.ConnectionError:
                        time.sleep(.02)
                self.fail("redis startup timeout")
            client=start()
            ctl.bus=Streams(ctl.cfg,"coordinator",client)
            for role,w in workers.items():
                w.bus=Streams(ctl.cfg,role,client)
            ctl.submit(TASK)
            ctl.tick()
            bus=workers["builder"].bus
            key,raw=bus.receive("builder")
            bus.claim_ms=1
            time.sleep(.02)
            self.assertEqual(bus.receive("builder"),(key,raw))
            client.shutdown(nosave=True)
            with self.assertRaises(redis.RedisError):
                bus.receive("builder")
            start()
            ctl.db.execute("UPDATE outbox SET sent=0")
            ctl.db.commit()
            for _ in range(45):
                ctl.tick()
                t=ctl.tasks()[0]
                if not t.get("job"):
                    break
                ctl.publish(ctl.bus)
                asyncio.run(workers[t["job"]["recipient"]].once())
            self.assertEqual(t["state"],"ready_for_human")


@unittest.skipUnless(os.getenv("AGENTDUO_DOCKER_TEST")=="1" and importlib.util.find_spec("redis"),
                     "requires AGENTDUO_DOCKER_TEST=1, Docker and redis-py")
class RedisContainer(unittest.TestCase):
    """Shipped redis.conf and the ACL rules of install.sh, in a throwaway container."""
    def test_acl_kill_and_recovery(self):
        import redis
        from hashlib import sha256
        repo=Path(__file__).resolve().parent.parent
        template=next(line.split('"')[1] for line in (repo/"scripts/install.sh").read_text().splitlines()
                      if line.strip().startswith('echo "user $bus on'))
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            ctl,workers=setup(root)
            for item in (ctl.db,ctl.guard,*(w.guard for w in workers.values())):
                self.addCleanup(item.close)
            keys={r:secrets.token_hex(32) for r in ("coordinator",*workers)}
            rules=["user default off"]
            for role,key in keys.items():
                read,write=("events","jobs:*") if role=="coordinator" else ("jobs:"+role,"events")
                rules.append(template.replace("$bus",role).replace("$digest",sha256(key.encode()).hexdigest())
                             .replace("$readkey",read).replace("$writekey",write))
            acl=root/"users.acl"
            acl.write_text("\n".join(rules)+"\n")
            acl.chmod(0o644)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
            name="agentduo-test-"+secrets.token_hex(4)
            def docker(*args):
                return subprocess.run(["docker",*args],check=True,capture_output=True,timeout=60)
            self.addCleanup(subprocess.run,["docker","rm","-fv",name],capture_output=True)
            docker("run","-d","--name",name,"-p",f"127.0.0.1:{port}:6379","--memory","384m",
                   "-v",f"{repo}/config/redis.conf:/etc/redis.conf:ro","-v",f"{acl}:/run/users.acl:ro",
                   "redis:7.4-bookworm","redis-server","/etc/redis.conf")
            clients={r:redis.Redis(host="127.0.0.1",port=port,username=r,password=k,socket_timeout=3)
                     for r,k in keys.items()}
            def ready():
                for _ in range(100):
                    try:
                        return clients["coordinator"].ping()
                    except redis.ConnectionError:
                        time.sleep(.1)
                self.fail(docker("logs",name).stdout.decode()[-2000:])
            ready()
            denied=redis.exceptions.NoPermissionError
            self.assertRaises(denied,clients["builder"].xadd,"agentduo:jobs:reviewer",{"data":"x"})
            self.assertRaises(denied,clients["builder"].xreadgroup,"reviewer","x",{"agentduo:jobs:reviewer":">"})
            self.assertRaises(denied,clients["builder"].flushall)
            anonymous=redis.Redis(host="127.0.0.1",port=port)
            self.assertRaises(redis.AuthenticationError,anonymous.ping)
            ctl.cfg.port=port
            ctl.bus=Streams(ctl.cfg,"coordinator",clients["coordinator"])
            for role,w in workers.items():
                w.bus=Streams(ctl.cfg,role,clients[role])
            ctl.submit(TASK)
            killed=False
            for _ in range(60):
                ctl.tick()
                t=ctl.tasks()[0]
                if not t.get("job"):
                    break
                if t["state"]=="correcting" and not killed:
                    killed=True
                    docker("kill",name)
                    with self.assertRaises(redis.RedisError):
                        workers["builder"].bus.receive("builder")
                    docker("start",name)
                    ready()
                    # A coordinator restart republishes from SQLite, possibly as a duplicate.
                    ctl.db.close()
                    ctl.guard.close()
                    ctl=Control(ctl.cfg,ctl.bus)
                    self.addCleanup(ctl.db.close)
                    self.addCleanup(ctl.guard.close)
                ctl.publish(ctl.bus)
                asyncio.run(workers[t["job"]["recipient"]].once())
            self.assertTrue(killed)
            self.assertEqual((t["state"],t["round"]),("ready_for_human",2))


@unittest.skipUnless(os.getenv("AGENTDUO_HOST_TEST")=="1","requires installed accounts and a running coordinator")
class Host(unittest.TestCase):
    def test_admin(self):
        self.assertIsInstance(request(Settings(),op="list"),list)

    def test_unix_accounts(self):
        for role in ("builder","reviewer","validator"):
            run=["runuser","-u","agentduo-"+role,"--","test"]
            for path in ("/run/agentduo/admin","/var/lib/agentduo/control/tasks.db",
                         "/etc/agentduo/coordinator.key","/var/run/docker.sock"):
                self.assertEqual(subprocess.call(run+["-r",path]),1)
            folder="/var/lib/agentduo/exchange/"+role
            self.assertEqual(subprocess.call(run+["-r",folder]),0)
            self.assertEqual(subprocess.call(run+["-w",folder]),1)
            self.assertEqual(subprocess.call(run+["-w",folder+"/out"]),0)
