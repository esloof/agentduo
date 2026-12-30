import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from agentduo.adapters import arguments,parse,wrap
from agentduo.execution import execute,sandbox
from agentduo.schemas import Command,Settings

JSONL=b"""{"type":"thread.started","thread_id":"abc"}
{"type":"turn.started"}
{"type":"item.completed","item":{"type":"agent_message","text":"working"}}
{"type":"item.completed","item":{"type":"agent_message","text":"{\\"summary\\":\\"done\\"}"}}
{"type":"turn.completed","usage":{"input_tokens":42}}
"""
CLAUDE=b'{"type":"result","subtype":"success","is_error":false,"session_id":"abc","structured_output":{"summary":"done"},"total_cost_usd":0.2}'


class Execution(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.p=Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def test_errors(self):
        for bad in (JSONL[:-3],JSONL.split(b'{"type":"turn.completed"')[0],
                    JSONL+b'{"type":"error"}',JSONL.replace(b"summary",b"bad"),b"x"*140000):
            self.assertRaises((ValueError,KeyError),parse,"codex","builder",0,bad)
        self.assertRaises(ValueError,parse,"codex","builder",1,JSONL)
        for bad in (CLAUDE.replace(b"false",b"true"),CLAUDE.replace(b"success",b"error_max_turns"),
                    CLAUDE.replace(b"structured_output",b"result")):
            self.assertRaises((ValueError,KeyError),parse,"claude","builder",0,bad)

    def test_warning_item(self):
        """Recorded from Codex 0.180.0: a warning item precedes turn.started."""
        first,rest=JSONL.split(b"\n",1)
        item=b'{"type":"item.completed","item":{"id":"item_0","type":"error","message":"x"%s}}'
        warned=first+b"\n"+item%b',"severity":"warning"'+b"\n"+rest
        self.assertEqual(parse("codex","builder",0,warned).content.summary,"done")
        for bad in (first+b"\n"+item%b""+b"\n"+rest,item%b',"severity":"warning"'+b"\n"+JSONL):
            self.assertRaises(ValueError,parse,"codex","builder",0,bad)

    def test_codex_host(self):
        from agentduo.adapters import CODEX_HOST,capabilities
        exe=self.p/"codex"
        exe.touch(0o755)
        self.assertNotIn("/opt/"+CODEX_HOST,wrap(exe,self.p,self.p,self.p,True))
        with self.assertRaisesRegex(RuntimeError,CODEX_HOST):
            capabilities(exe,"codex")
        (self.p/CODEX_HOST).touch(0o755)
        self.assertIn("/opt/"+CODEX_HOST,wrap(exe,self.p,self.p,self.p,True))

    def test_stubs(self):
        for name,data in (("codex",JSONL),("claude",CLAUDE)):
            exe=self.p/name
            exe.write_text(f"""#!/usr/bin/python3
import sys,json
assert sys.stdin.read()=='hello'
open('args','w').write(json.dumps(sys.argv[1:]))
sys.stdout.buffer.write({data!r})
sys.stderr.write('diagnostic')
""")
            exe.chmod(0o700)
            for role in ("builder","reviewer"):
                argv=arguments(name,role,Settings(),"{}",5)
                code,out,err=asyncio.run(execute([str(exe),*argv],self.p,{},5,data=b"hello"))
                self.assertEqual(err,b"diagnostic")
                actual=json.loads((self.p/"args").read_text())
                self.assertEqual(argv,actual)
                self.assertIn((("workspace-write" if role=="builder" else "read-only") if name=="codex"
                               else ("acceptEdits" if role=="builder" else "dontAsk")),actual)
                if role=="builder":
                    self.assertEqual(parse(name,role,code,out).content.summary,"done")
                else:
                    self.assertRaises(ValueError,parse,name,role,code,out)

    def test_pipes(self):
        argv=[sys.executable,"-c",'import sys;sys.stdout.write("a"*300000);sys.stderr.write("b"*300000)']
        code,out,err=asyncio.run(execute(argv,self.p,{},5))
        self.assertEqual((code,len(out),len(err)),(0,300000,300000))
        self.assertRaises(ValueError,asyncio.run,execute(argv,self.p,{},5,limit=100))

    def test_kill_group(self):
        script="""import os,time,signal
signal.signal(signal.SIGTERM,signal.SIG_IGN)
if not os.fork():
    time.sleep(1.2)
    open('escaped','w').close()
else:
    open('started','w').close()
    time.sleep(10)"""
        for cancel in (False,True):
            def allowed():
                return not cancel or not (self.p/"started").exists()
            self.assertRaises(InterruptedError if cancel else TimeoutError,asyncio.run,
                execute([sys.executable,"-c",script],self.p,{},3 if cancel else .3,allowed))
            (self.p/"started").unlink()
            time.sleep(.65)
            self.assertFalse((self.p/"escaped").exists())

    def test_isolation(self):
        for name in ("secret","admin","central.db"):
            (self.p/name).touch()
        work=self.p/"work"
        work.mkdir()
        code=f"""import os,socket
assert not any(os.path.exists({str(self.p)!r}+'/'+n) for n in ('secret','admin','central.db'))
assert not os.path.exists('/run/agentduo/admin')
assert 'SECRET' not in os.environ
assert len(open('/proc/net/dev').read().splitlines())==3
try:
    socket.create_connection(('127.0.0.1',6387),.2)
except OSError: pass
else: raise AssertionError
for path in ('/escape','/usr/escape'):
    try: open(path,'w')
    except OSError: pass
    else: raise AssertionError
open('/tmp/temp','w').close()
open('ok','w').close()
"""
        cmd=Command(argv=["/usr/bin/python3","-c",code],timeout_seconds=5)
        status,_,err=asyncio.run(execute(sandbox(work,Settings(),cmd),work,{},5))
        self.assertEqual(status,0,err)
        self.assertTrue((work/"ok").is_file())

    def test_process_limit(self):
        code="""import os,time
n=0
try:
    while n<200:
        if not os.fork():
            time.sleep(2)
            os._exit(0)
        n+=1
except OSError: pass
print(n)"""
        cmd=Command(argv=["/usr/bin/python3","-c",code],timeout_seconds=5)
        status,out,err=asyncio.run(execute(sandbox(self.p,Settings(),cmd),self.p,{},10))
        self.assertEqual(status,0,err)
        self.assertTrue(20<int(out)<40,out)

    def test_readonly(self):
        (self.p/"schema.json").touch()
        for d in ("auth","work"):
            (self.p/d).mkdir()
        (self.p/"work/a").write_text("intact")
        argv=wrap(Path("/usr/bin/python3"),self.p/"auth",self.p/"work",self.p,False)
        code,_,err=asyncio.run(execute(argv+["-c","open('a','w')"],self.p,{},5))
        self.assertNotEqual(code,0)
        self.assertIn(b"Read-only file system",err)
        self.assertEqual((self.p/"work/a").read_text(),"intact")
