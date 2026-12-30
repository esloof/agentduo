import json
import os
import shutil
import stat
import tempfile
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path
from uuid import uuid4
from .storage import atomic

ENV={"PATH":"/usr/bin:/bin","HOME":"/nonexistent","GIT_CONFIG_NOSYSTEM":"1",
     "GIT_CONFIG_GLOBAL":"/dev/null","GIT_ATTR_NOSYSTEM":"1","GIT_ALLOW_PROTOCOL":"file",
     "GIT_AUTHOR_NAME":"AgentDuo","GIT_AUTHOR_EMAIL":"local@localhost",
     "GIT_COMMITTER_NAME":"AgentDuo","GIT_COMMITTER_EMAIL":"local@localhost"}
FORBIDDEN={".git",".gitattributes",".gitmodules",".claude",".codex",".mcp.json",
           ".agents","claude.md","agents.md",".env",".lfsconfig"}


def git(repo,*args,data=None,index=None):
    return subprocess.run(["/usr/bin/git","-c","core.hooksPath=/dev/null",*args],
        cwd=repo,env=ENV|({"GIT_INDEX_FILE":str(index)} if index else {}),input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
        timeout=45,check=True).stdout


def safe(name):
    if (name.lower() in FORBIDDEN or name in (".","..","") or "/" in name
        or any(ord(c)<32 for c in name)):
        raise ValueError("unsupported path: "+repr(name))


TESTS=("test*.py","*_test.py")


def protected(path,patterns):
    name=path.rsplit("/",1)[-1]
    return any(fnmatchcase(path if "/" in p else name,p) for p in patterns)


def copy_tree(src: Path,dst: Path, writable=False):
    remaining=32*1024**2
    count=0

    def visit(fd,target,depth):
        nonlocal count,remaining
        if depth>32:
            raise ValueError("depth")
        target.mkdir(mode=0o750)
        target.chmod(0o2770 if writable else 0o2750)
        with os.scandir(fd) as entries:
            for entry in entries:
                count+=1
                if count>4096:
                    raise ValueError("count")
                safe(entry.name)
                out=target/entry.name
                info=entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    child=os.open(entry.name,os.O_NOFOLLOW|os.O_DIRECTORY,dir_fd=fd)
                    try:
                        visit(child,out,depth+1)
                    finally:
                        os.close(child)
                elif stat.S_ISREG(info.st_mode) and info.st_nlink==1:
                    file=os.open(entry.name,os.O_NOFOLLOW|os.O_NONBLOCK|os.O_RDONLY,dir_fd=fd)
                    with os.fdopen(file,"rb") as f:
                        actual=os.fstat(file)
                        if not stat.S_ISREG(actual.st_mode) or actual.st_nlink!=1:
                            raise ValueError("unsafe file")
                        data=f.read(min(remaining,4*1024**2)+1)
                    remaining-=len(data)
                    if remaining<0 or len(data)>4*1024**2 or data.startswith(b"version https://git-lfs"):
                        raise ValueError("size/LFS")
                    mode=0o660 if writable else 0o640
                    atomic(out,data,mode | (0o110 if actual.st_mode&0o111 else 0))
                else:
                    raise ValueError("unsafe object")
    fd=os.open(src,os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        visit(fd,dst,0)
    finally:
        os.close(fd)


class Repo:
    def __init__(self,root):
        self.path=root/"control/repo"

    def register(self,source):
        if not source.is_absolute() or not (source/".git").is_dir() or self.path.exists():
            raise ValueError("expected absolute local Git repository, one registration")
        tmp=self.path.with_name(str(uuid4()))
        try:
            git(tmp.parent,"clone","--no-local","--no-checkout","--single-branch","--",
                str(source.resolve()),str(tmp))
            if git(tmp,"rev-parse","--show-object-format").strip()!=b"sha1":
                raise ValueError("unsupported Git format")
            total=0
            for index,row in enumerate(git(tmp,"ls-tree","-rlz","HEAD").split(b"\0")[:-1]):
                head,name=row.split(b"\t",1)
                if head.split()[0] not in (b"100644",b"100755") or int(head.split()[-1])>4194304:
                    raise ValueError("submodule, symlink or oversize")
                total+=int(head.split()[-1])
                if index>=4096 or total>32*1024**2:
                    raise ValueError("repository limit")
                for part in name.decode().split("/"):
                    safe(part)
            git(tmp,"remote","remove","origin")
            git(tmp,"checkout","--detach","HEAD")
            copy_tree_without_git(tmp)
            tmp.rename(self.path)
        finally:
            if tmp.exists():
                shutil.rmtree(tmp)
        return self.base()

    def base(self):
        return git(self.path,"rev-parse","HEAD").decode().strip()

    def export(self,commit,target,writable=False):
        with tempfile.TemporaryDirectory(dir=self.path.parent) as tmp:
            index=Path(tmp)/"index"
            git(self.path,"read-tree",commit,index=index)
            git(self.path,"checkout-index","-a","--prefix="+tmp+"/export/",index=index)
            (Path(tmp)/"export").mkdir(exist_ok=True)
            copy_tree(Path(tmp)/"export",target,writable)

    def restore_tests(self,snapshot,base,patterns):
        """Put protected files back as they are in base. Returns restored paths, added paths and
        whether base has protected test modules."""
        tracked={}
        for row in git(self.path,"ls-tree","-rz",base).split(b"\0")[:-1]:
            head,name=row.split(b"\t",1)
            tracked[name.decode()]=head.decode().split()
        for cache in list(snapshot.rglob("__pycache__")):
            if cache.is_dir():
                shutil.rmtree(cache)
        restored=[]
        for name,(mode,_,oid) in tracked.items():
            if not protected(name,patterns) and "__pycache__" not in name.split("/"):
                continue
            path=snapshot/name
            data=git(self.path,"cat-file","blob",oid)
            executable=mode=="100755"
            if path.is_file() and path.read_bytes()==data and bool(path.stat().st_mode&0o100)==executable:
                continue
            path.parent.mkdir(mode=0o750,parents=True,exist_ok=True)
            atomic(path,data,0o750 if executable else 0o640)
            if protected(name,patterns):
                restored.append(name)
        added=[n for p in snapshot.rglob("*") if p.is_file()
               and (n:=str(p.relative_to(snapshot))) not in tracked and protected(n,patterns)]
        return sorted(restored),sorted(added),any(
            protected(n,patterns) and protected(n,TESTS) for n in tracked)

    def commit(self,src,parent,base,folder,patterns=()):
        snapshot=folder/"source"
        # A replay after a process crash can reuse only a completed rename.
        if not snapshot.exists():
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                staged=Path(temp)/"source"
                copy_tree(src,staged)
                changes=self.restore_tests(staged,base,patterns)
                atomic(folder/"tests.json",json.dumps(changes).encode())
                staged.rename(snapshot)
        # A private index: a killed Git process must not leave a lock for later tasks.
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            def run(*args):
                return git(self.path,"--work-tree="+str(snapshot),*args,index=Path(temp)/"index").decode().strip()
            run("read-tree","--empty")
            run("add","--force","--all","--",".")
            tree=run("write-tree")
        sha=git(self.path,"commit-tree",tree,"-p",parent,"-m","AgentDuo candidate").decode().strip()
        git(self.path,"update-ref","refs/agentduo/"+folder.name,sha)
        patch=git(self.path,"diff","--binary","--no-ext-diff","--no-textconv",base,sha)
        atomic(folder/"candidate.patch",patch)
        return sha,json.loads((folder/"tests.json").read_text())


def copy_tree_without_git(repo):
    with tempfile.TemporaryDirectory(dir=repo.parent) as tmp:
        git(repo,"checkout-index","-a","--prefix="+tmp+"/export/")
        copy_tree(Path(tmp)/"export",Path(tmp)/"checked")
