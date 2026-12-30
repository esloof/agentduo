import argparse
import asyncio
import base64
import grp
import json
import os
import pwd
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

from .bus import Streams
from .coordinator import Control,KINDS
from .demo import demo
from .execution import sandbox
from .schemas import Settings,Command
from .state import ACTIVE

from .worker import Worker

CONFIG=Path("/etc/agentduo/config.yaml")


def metadata(t):
    data={k:v for k,v in t.items() if k not in ("settings","task","checks","job")}
    data["cost_usd"]="unknown" if t["unknown"] or t["uncertain"] else t["known_usd"]
    if t.get("job"):
        data["deadline_at"]=t["job"]["deadline_at"]
        data["attempt_id"]=t["job"]["attempt_id"]
    return data


def dispatch(control,req):
    op=req["op"]
    tasks=control.tasks()
    if op=="list":
        return [{k:t[k] for k in ("id","state","reason")} for t in tasks]
    if op=="register":
        control.space()
        return control.repo.register(Path(req["path"]))
    if op=="submit":
        return control.submit(req["task"])
    t=next(t for t in tasks if t["id"]==req["id"])
    if op=="cancel":
        control.cancel(t)
    elif op=="retry":
        if t.get("expired"):
            raise ValueError("task expired")
        if t["state"] not in ("failed","cancelled","needs_human") or control.running():
            raise ValueError("not retryable or running marker present")
        if t["uncertain"] and not req.get("accept"):
            raise ValueError("unknown earlier costs, use --accept-uncertain")
        return {"prior":t["id"],"uncertain":t["uncertain"],"id":control.submit(t["task"],t["id"])}
    elif op=="artifacts":
        files={}
        for step in t["steps"]:
            folder=control.private/step["id"]
            for name in ("report.json","summary.txt","candidate.patch"):
                if (folder/name).is_file():
                    files[step["id"]+"/"+name]=folder/name
        if req.get("name"):
            with files[req["name"]].open("rb") as f:
                f.seek(int(req.get("offset",0)))
                return base64.b64encode(f.read(49152)).decode()
        return list(files)
    elif op not in ("status","logs"):
        raise ValueError("unknown operation")
    return metadata(t)


def authorized(conn):
    _,uid,gid=struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
    return uid==0 or grp.getgrnam("agentduo-admin").gr_gid in os.getgrouplist(pwd.getpwuid(uid).pw_name,gid)


def serve(sock,control):
    try:
        conn,_=sock.accept()
    except BlockingIOError:
        return
    with conn:
        conn.settimeout(1)
        if not authorized(conn):
            return
        try:
            raw=conn.makefile("rb").readline(65537)
            if len(raw)>65536:
                raise ValueError("request too large")
            reply={"data":dispatch(control,json.loads(raw))}
        except (ValueError,KeyError,StopIteration,TypeError,OSError,subprocess.SubprocessError) as exc:
            reply={"error":str(exc)[:180] if type(exc)==ValueError else type(exc).__name__}
        try:
            conn.sendall(json.dumps(reply).encode())
        except OSError:
            pass


def request(cfg,**req):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(60)
        s.connect(cfg.socket)
        s.sendall(json.dumps(req).encode()+b"\n")
        reply=json.load(s.makefile("rb"))
    if "error" in reply:
        raise SystemExit(reply["error"])
    return reply["data"]


def doctor(cfg):
    from .adapters import capabilities
    ok=True
    from importlib.metadata import version,PackageNotFoundError
    for package in ("pydantic","PyYAML","redis"):
        try:
            print(package,version(package))
        except PackageNotFoundError:
            print(package,"ontbreekt")
            ok=False
    for name in ("codex","claude"):
        path=cfg.paths[name]
        if not CONFIG.exists():
            path=shutil.which(name)
        try:
            print(name,capabilities(path,name))
        except Exception as exc:
            print(name,"niet beschikbaar",type(exc).__name__)
            ok=False
    for cmd in (["git","--version"],["docker","compose","version"],["docker","info","--format","{{.ServerVersion}}"],
                ["systemctl","--version"],["bwrap","--version"]):
        try:
            print(cmd[0],subprocess.check_output(cmd,stderr=subprocess.DEVNULL,timeout=10).decode().splitlines()[0])
        except Exception:
            print(cmd,"niet beschikbaar")
            ok=False
    with tempfile.TemporaryDirectory() as d:
        cmd=Command(argv=["/usr/bin/true"],timeout_seconds=5)
        if subprocess.run(sandbox(Path(d),cfg,cmd),env={},timeout=10).returncode:
            print("Isolatie geblokkeerd")
            ok=False
        else:
            print("Netwerknamespace en bubblewrap OK")
    print(os.uname().machine,sys.version.split()[0],Path("/proc/meminfo").read_text().splitlines()[0],
          "Vrij MiB",shutil.disk_usage(cfg.root if CONFIG.exists() else ".").free//1048576)
    if not ok:
        raise SystemExit(1)


async def service(cfg,role):
    try:
        from redis.exceptions import RedisError
    except ImportError:
        raise SystemExit("redis-py ontbreekt") from None
    account="control" if role=="coordinator" else role
    if (pwd.getpwuid(os.getuid()).pw_name!="agentduo-"+account or
        "NoNewPrivs:\t1" not in Path("/proc/self/status").read_text() or
        not os.statvfs("/usr").f_flag & os.ST_RDONLY or os.access("/var/run/docker.sock",os.W_OK)):
        raise SystemExit("Serviceaccount of hardening ontbreekt")
    if role=="builder":
        os.umask(0o007)
    bus=Streams(cfg,role)
    if role=="coordinator":
        ctl=Control(cfg,bus)
        path=Path(cfg.socket)
        path.unlink(missing_ok=True)
        sock=socket.socket(socket.AF_UNIX)
        sock.bind(cfg.socket)
        os.chown(path,-1,grp.getgrnam("agentduo-admin").gr_gid)
        path.chmod(0o660)
        sock.listen(10)
        sock.setblocking(False)
    else:
        worker=Worker(cfg,role,bus,False)
    failures=0
    while True:
        try:
            if role=="coordinator":
                serve(sock,ctl)
                ctl.tick()
            else:
                await worker.once()
            failures=0
        except RedisError:
            import random
            failures+=1
            if failures>cfg.max_transport_retries:
                raise SystemExit("Redis unavailable")
            await asyncio.sleep(2**(failures-1)+random.random())


def main():
    os.umask(0o027)
    parser=argparse.ArgumentParser(prog="agentduo")
    sub=parser.add_subparsers(dest="op",required=True)
    for name in ("doctor","list"):
        sub.add_parser(name)
    sub.add_parser("demo").add_argument("--mock",action="store_true",required=True)
    sub.add_parser("run").add_argument("role",choices=["coordinator",*KINDS])
    sub.add_parser("submit").add_argument("--file",required=True,type=Path)
    sub.add_parser("repo").add_subparsers(dest="op",required=True).add_parser("register").add_argument("path")
    for name in ("status","logs","retry","cancel","artifacts"):
        p=sub.add_parser(name)
        p.add_argument("id")
        if name=="logs":
            p.add_argument("--follow",action="store_true")
        if name=="retry":
            p.add_argument("--accept-uncertain",action="store_true",dest="accept")
        if name=="artifacts":
            p.add_argument("--get",dest="name")
    args=vars(parser.parse_args())
    op=args["op"]
    if op=="demo":
        asyncio.run(demo())
        return
    cfg=Settings.model_validate(yaml.safe_load(CONFIG.read_text())) if CONFIG.exists() else Settings()
    if op=="doctor":
        return doctor(cfg)
    if op=="run":
        return asyncio.run(service(cfg,args["role"]))
    if op=="submit":
        args["task"]=yaml.safe_load(args.pop("file").read_text())
    if args.get("name"):
        offset=0
        while chunk:=base64.b64decode(request(cfg,**args,offset=offset)):
            sys.stdout.buffer.write(chunk)
            offset+=len(chunk)
        return
    last=None
    while True:
        data=request(cfg,**args)
        if last!=data:
            print(json.dumps(data,indent=2),flush=True)
            last=data
        if not args.get("follow") or data["state"] not in ACTIVE|{"queued"}:
            break
        time.sleep(1)


if __name__=="__main__":
    main()
