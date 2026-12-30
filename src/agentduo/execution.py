import asyncio
import os
import signal
import time
import shutil
import re
from .schemas import Check,Report


def redact(s):
    return re.sub(r"(?i)(?:bearer\s+|(?:token|secret|password|api[_-]?key)\s*[:=]\s*|sk-)[^\s]+","[REDACTED]",s)


async def execute(argv,cwd,env,seconds,allowed=lambda:True,data=b"",limit=524288,progress=None):
    if len(data)>1048576 or not allowed():
        raise ValueError("input or cancelled")
    proc=await asyncio.create_subprocess_exec(*argv,cwd=cwd,env=env,start_new_session=True,
        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    async def read(stream):
        buf=bytearray()
        while chunk:=await stream.read(16384):
            buf.extend(chunk)
            if progress is not None:
                progress[0]+=len(chunk)
            if len(buf)>limit:
                raise ValueError("output limit")
        return bytes(buf)
    async def feed():
        try:
            proc.stdin.write(data)
            await proc.stdin.drain()
        except (BrokenPipeError,ConnectionResetError):
            pass
        finally:
            proc.stdin.close()
        return await proc.wait()
    futures=[asyncio.create_task(c) for c in (feed(),read(proc.stdout),read(proc.stderr))]
    group=asyncio.gather(*futures)
    try:
        async with asyncio.timeout(seconds):
            while not group.done():
                if not allowed():
                    raise InterruptedError()
                await asyncio.wait([group],timeout=.2)
            return group.result()
    finally:
        try:
            os.killpg(proc.pid,signal.SIGTERM)
            await asyncio.sleep(.4)
            os.killpg(proc.pid,signal.SIGKILL)
        except ProcessLookupError:
            pass
        for task in futures:
            task.cancel()
        await asyncio.gather(group,*futures,return_exceptions=True)
        # Drain paused asyncio pipes after a size abort, once the namespace has exited.
        async def drain(stream):
            while await stream.read(16384):
                pass
        await asyncio.wait_for(asyncio.gather(drain(proc.stdout),drain(proc.stderr)),3)
        await asyncio.wait_for(proc.wait(),3)


def sandbox(work,cfg,command):
    # RLIMIT_NPROC counts per user namespace. Set it after unshare, or every host
    # process of the same UID counts towards the limit.
    return ["/usr/bin/unshare","-Urn","/usr/bin/prlimit",f"--as={cfg.memory_mb*1048576}",f"--nproc={cfg.processes}",
        f"--cpu={command.timeout_seconds}","--fsize=16777216","--nofile=128","--",
        "/usr/bin/bwrap","--die-with-parent","--unshare-pid",
        "--unshare-ipc","--unshare-uts","--cap-drop","ALL","--ro-bind","/usr","/usr",
        "--symlink","usr/lib","/lib","--symlink","usr/bin","/bin","--proc","/proc","--dev","/dev","--tmpfs","/tmp",
        "--bind",str(work),"/work","--chdir","/work","--remount-ro","/","--",*command.argv]


def completed(argv,out,err):
    """A zero exit alone proves nothing: code under test can call os._exit(0)."""
    if "unittest" in argv:
        return re.search(rb"^Ran [1-9]\d* tests? in .*\n\nOK",err,re.M)
    if "pytest" in argv:
        return re.search(rb"\b[1-9]\d* passed\b",out)
    return True


async def validate(cfg,source,scratch,commit,allowed,progress,added=()):
    """Run every command in a fresh copy, first without test files added by the builder."""
    checks=[]
    runs=[(c,skip) for skip in ([added,()] if added else [()]) for c in cfg.commands]
    for number,(command,skip) in enumerate(runs):
        work=scratch/f"test-{number}"
        shutil.copytree(source,work)
        for name in skip:
            (work/name).unlink()
        start=time.monotonic()
        argv=sandbox(work,cfg,command)
        code,out,err=await execute(argv,work,{"PATH":"/usr/bin","HOME":"/tmp","LANG":"C.UTF-8"},
            command.timeout_seconds,allowed,limit=16384,progress=progress)
        if code in (126,127) or code<0 or any(s in err for s in (
            b"bwrap:",b"unshare:",b"prlimit:",b"ModuleNotFoundError",b"Ran 0 tests")):
            raise RuntimeError("isolation or dependency")
        if code==0 and not completed(command.argv,out,err):
            raise RuntimeError("tests did not complete")
        checks.append(Check(argv=argv,exitcode=code,duration=time.monotonic()-start,
            stdout=redact(out.decode(errors="replace")),stderr=redact(err.decode(errors="replace")),
            candidate_commit=commit))
    return Report(content=checks)
