"""One consumer process per role, enforced by a local lifetime lock."""
import time
from pathlib import Path
from uuid import uuid4

from .schemas import Event
from .storage import atomic


class FileBus:
    def __init__(self, path: Path):
        self.path=path

    def send(self, raw):
        atomic(self.path/(Event.parse(raw).recipient+"-"+str(uuid4())),raw)

    def receive(self,role):
        for path in self.path.glob(role+"-*"):
            return path,path.read_bytes()
        time.sleep(.025)

    def ack(self,key):
        key.unlink(missing_ok=True)

    def dead(self,key):
        key.rename(self.path/("dead-"+str(uuid4())))


class Streams:
    def __init__(self,cfg,role,client=None):
        import redis
        self.client=client if client is not None else redis.Redis(host="127.0.0.1",port=cfg.port,username=role,
            password=Path("/etc/agentduo/"+role+".key").read_text().strip(),
            socket_timeout=3,socket_connect_timeout=2)
        self.stream="agentduo:"+("events" if role=="coordinator" else "jobs:"+role)
        self.group=role
        self.consumer=str(uuid4())
        self.claim_ms=cfg.lease_timeout_seconds*1000
        self.cursor="0-0"

    def send(self,raw):
        role=Event.parse(raw).recipient
        self.client.xadd("agentduo:"+("events" if role=="coordinator" else "jobs:"+role),{"data":raw})

    def receive(self,role):
        from redis.exceptions import ResponseError
        c,s,g=self.client,self.stream,self.group
        try:
            c.xgroup_create(s,g,"0-0",mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise
        claimed=c.xautoclaim(s,g,self.consumer,self.claim_ms,self.cursor,count=1)
        self.cursor=claimed[0]
        rows=claimed[1]
        if not rows:
            batch=c.xreadgroup(g,self.consumer,{s:">"},count=1,block=200)
            if not batch:
                return
            rows=batch[0][1]
        key,data=rows[0]
        return key,data.get(b"data",b"")

    def ack(self,key):
        with self.client.pipeline(transaction=False) as p:
            p.xack(self.stream,self.group,key)
            p.xdel(self.stream,key)
            p.execute()

    def dead(self,key):
        self.client.xadd("agentduo:deadletter",{"id":key,"group":self.group},maxlen=500)
        self.ack(key)
