#!/usr/bin/env python3
"""Inventory a locally built test image. Only package coordinates go to OSV."""
import json, subprocess, sys, tomllib, urllib.request

def run(entry, *args):
    return subprocess.check_output(["docker","run","--rm","--network","none","--entrypoint",
                                    entry,sys.argv[1],*args],text=True)

if len(sys.argv)==2:
    packages=json.loads(run("python","-c", """
import importlib.metadata as m,sys,json,hashlib
from cryptography.hazmat.backends.openssl import backend
def row(d):
    return [d.name,d.version,d.metadata.get('License-Expression') or (d.metadata.get('License') or '').split('\\n')[0][:96],
            [x for x in d.metadata.get_all('Classifier',[]) if x.startswith('License ::')]]
print(json.dumps(dict(python=sys.version.split()[0],packages=sorted(map(row,m.distributions())),
    wheel_ssl=backend.openssl_version_text(),
    tdjson_sha256=hashlib.sha256(m.distribution('python-telegram').locate_file('telegram/lib/libtdjson.so').read_bytes()).hexdigest())))
"""))
    packages["debian"]=[line.split("\t") for line in run("dpkg-query","-W",
        "-f=" + "${Package}\t${Version}\t${source:Package}\t${source:Version}\n").splitlines()]
    packages["uv"]=run("/bin/uv","--version").strip()
    packages["system_pip"]=run("/usr/local/bin/python","-c","import pip; print(pip.__version__)").strip()
    print(json.dumps(packages,indent=2))
else:
    inventory=json.load(open(sys.argv[1]))
    if sys.argv[2]=="osv":
        deps={p["name"]:p["version"] for p in tomllib.load(open("uv.lock","rb"))["package"]
              if "registry" in p["source"]}
        for line in open("build.lock"):
            if "==" in line:
                name,version=line.split()[0].split("==")
                deps[name]=version
        deps.update(pip=inventory["system_pip"],hatchling="1.33.0",uv=inventory["uv"].split()[1])
        body={"queries":[{"package":{"name":k,"ecosystem":"PyPI"},"version":v} for k,v in deps.items()]}
        req=urllib.request.Request("https://api.osv.dev/v1/querybatch",data=json.dumps(body).encode(),
                                   headers={"Content-Type":"application/json"})
        results=json.load(urllib.request.urlopen(req,timeout=60))["results"]
        findings={k:[x["id"] for x in r["vulns"]] for k,r in zip(deps,results,strict=True) if r.get("vulns")}
    elif sys.argv[2]=="debian":
        db=json.load(urllib.request.urlopen("https://security-tracker.debian.org/tracker/data/json",timeout=120))
        deps=dict((s,v) for _,_,s,v in inventory["debian"])
        findings={}
        for name,v in deps.items():
            for cve,entry in db.get(name,{}).items():
                r=entry["releases"].get("bookworm",{})
                fix=r.get("fixed_version")
                if r.get("status")=="open" or (fix and fix!="0" and subprocess.run(
                    ["dpkg","--compare-versions",v,"lt",fix]).returncode==0):
                    findings.setdefault(name,{})[cve]=r
    else:
        raise SystemExit("choose osv or debian")
    print(json.dumps(dict(checked=len(deps),findings=findings),indent=2))
    sys.exit(int(bool(findings)))
