#!/usr/local/bin/python3
"""Register a local Antra server without replacing existing client preferences."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib

def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"Refusing to replace a symlink at {path}")
    if path.exists() and path.read_text()==data:
        return
    with tempfile.NamedTemporaryFile(mode="w",dir=path.parent,delete=False) as f:
        f.write(data)
    os.replace(f.name,path)

def install(home):
    base=home/"Library/Application Support"
    target=base/"Antra/agent"
    server=target/"antra_mcp.py"
    entry={"command":sys.executable,"args":["-I",str(server)]}
    changes={}
    for path in [base/"Claude/claude_desktop_config.json",home/".claude.json"]:
        cfg=json.loads(path.read_text()) if path.exists() else {}
        servers=cfg.setdefault("mcpServers",{})
        if "antra" in servers and servers["antra"]!=entry:
            raise ValueError(f"Different Antra entry exists in {path}")
        if "antra" not in servers:
            servers["antra"]=entry
            changes[path]=json.dumps(cfg,indent=2,ensure_ascii=False)+"\n"
    path=home/".codex/config.toml"
    data=path.read_text() if path.exists() else ""
    servers=tomllib.loads(data).get("mcp_servers",{})
    if "antra" not in servers:
        data+='\n[mcp_servers.antra]\ncommand = '+json.dumps(entry["command"])+'\nargs = '+json.dumps(entry["args"])+'\ntool_timeout_sec = 1900\n'
        tomllib.loads(data)
        changes[path]=data
    elif servers["antra"].get("args")!=entry["args"] or servers["antra"].get("command")!=entry["command"]:
        raise ValueError("A different Codex Antra server already exists")
    target.mkdir(mode=0o700,parents=True,exist_ok=True)
    if target.is_symlink() or target.stat().st_mode & 0o777 != 0o700:
        raise ValueError("Antra agent directory must be private")
    compile(SERVER, str(server), "exec")
    save(server,SERVER)
    for path,data in changes.items():
        save(path,data)
    print("Antra registered for Claude Desktop, Claude Code and Codex.")
    calls = [
        {"method":"initialize","params":{"protocolVersion":"2025-06-18"}},
        {"method":"tools/list"},
        {"method":"tools/call","params":{"name":"status","arguments":{}}}
    ]
    request = "".join(json.dumps(dict(c,jsonrpc="2.0",id=i))+"\n" for i,c in enumerate(calls))
    try:
        result = subprocess.run([sys.executable, "-I", str(server)], input=request,
                                capture_output=True, text=True, timeout=12, check=True,
                                env=dict(os.environ, HOME=str(home)))
        init, listing, reply = [json.loads(line)["result"] for line in result.stdout.splitlines()]
        print("Antra MCP tools available", len(listing["tools"]))
        if not (target/"antra.sock").is_socket():
            print("Open the MCP-enabled Antra app for live controls.")
        elif reply.get("isError"):
            print("Could not verify the live connection.", reply["content"][0]["text"])
        elif json.loads(reply["content"][0]["text"]).get("live"):
            print("Live connection to Antra verified.")
        else:
            print("Open the MCP-enabled Antra app for live controls.")
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as exc:
        print("Registration saved. Connection check could not complete.", exc)
    print("Restart Claude Desktop, Claude Code and Codex, then ask for Antra status.")

# Bundle tools/antra_mcp.py so this file also works when downloaded by itself.
SERVER = r'''"""Antra local MCP server. Python 3.9+, no dependencies or network listener."""
import json
import socket
import sys
from pathlib import Path

DATA = Path.home() / ("Library/Application Support/Antra" if sys.platform == "darwin" else ".local/share/Antra")
TOOLS = {}
WRITES = {"open","player","format","export","download","selection","resume","retry","rename","remove","cancel","sync","version_keep","version_undo"}
FIELDS = {
    "confirm": {"type":"boolean","enum":[True],"description":"Only after explicit user confirmation."},
    "index": {"type":"integer","minimum":0},
    "indices": {"type":"array","items":{"type":"integer","minimum":0},"minItems":1},
    "offset": {"type":"integer","minimum":0,"description":"Character offset to continue a long response."},
    "kind": {"type":"string","enum":["song","album","artist"]},
}

def register(name, description, args=""):
    fields = args.split()
    if name not in WRITES:
        fields.append("offset?")
    props = {f.rstrip("?"):FIELDS.get(f.rstrip("?"),{"type":"string","minLength":1}) for f in fields}
    if name=="open":
        props["kind"]={"type":"string","enum":["tab.url","tab.artist","tab.library","tab.discover","versions",
            "win.music","win.history","win.analyzer","win.availability","win.themes","win.folder","win.settings"]}
    if name=="player":
        props["kind"]={"type":"string","enum":["play","pause","resume","previous","next"]}
    if name in ("export","format"):
        props["format"]={"type":"string","enum":["csv","m3u8","xspf","json","txt"] if name=="export" else ["lossless","alac","aac","mp3"]}
    if "source" in props:
        sources = ["apple","spotify"] if name in ("search","genres","discover") else (
            ["apple","tidal","spotify"] if name=="connected_library" else ["apple","tidal","qobuz"])
        props["source"] = {"type":"string","enum":sources}
    TOOLS[name] = dict(name=name,description=description,
        inputSchema=dict(type="object",properties=props,additionalProperties=False,
                         required=[f for f in fields if not f.endswith("?")]),
        annotations={"readOnlyHint":name not in WRITES,"destructiveHint":name in WRITES})

register("open","Open a named Antra screen. Settings and sign-in stay in the app.","kind")
register("player","Send a playback command. For play provide library release path and zero-based index.","kind path? index?")
register("format","Change default audio format after confirmation. lossless is FLAC.","format confirm")
register("export","Export a playlist. Choose destination in Antra's save dialog.","url format")
register("status","Check the live Antra build, library folder and audio preferences.")
register("queue","Check active, failed and pending jobs.")
register("history","Read recent downloads and source counts, newest first.")
register("library","List downloaded albums and playlists.")
register("release","Inspect an album or playlist by library-relative path.","path")
register("lyrics","Read embedded lyrics by library-relative audio path.","path")
register("analyze","Analyze a track inside the music library.","path")
register("connected_library","List saved music from a connected account.","source")
register("search","Find songs, albums or artists. Default Apple Music song search.","query kind? source?")
register("genres","List discovery genres for a region.","region? source?")
register("discover","Browse music by region and genre.","region? genre? source?")
register("preview","Preview a release before downloading.","url")
register("availability","Check album availability across providers.","url")
register("discography","List an artist's releases.","url")
register("download","Queue one authorized HTTPS music link. May start immediately.","url title?")
register("selection","Queue selected zero-based track indices from preview.","id indices title?")
register("resume","Resume waiting jobs.")
register("retry","Retry a saved job by queue ID.","id")
register("rename","Rename a queued job.","id title")
register("remove","Remove a queue item after confirmation.","id confirm")
register("cancel","Stop the current download after confirmation.","confirm")
register("sync","Run configured playlist sync after confirmation.","confirm")
register("version_scan","Scan for alternate recordings only on explicit request. May take minutes.")
register("version_keep","Keep a version by group ID and zero-based copy index. Moves files and updates playlists.","id index confirm")
register("version_undo","Restore the last version selection and playlist changes.","confirm")
register("health","Probe a music provider's availability.","source")
register("network","Run Antra network diagnostics.")

def clean(x):
    if isinstance(x,list):
        return [clean(v) for v in x]
    if isinstance(x,dict):
        return {k:clean(v) for k,v in x.items() if not any(s in k.lower() for s in
                ("token","cookie","password","authorization","secret","audio_url","artwork_url","api_key","headers","stream_url"))}
    if isinstance(x,str) and x.startswith(("http://","https://")):
        return x.split("?")[0]
    return x

def saved(tool):
    if tool=="status":
        cfg=json.loads((DATA/"config.json").read_text())
        return dict(live=False,folder=cfg.get("download_path"),format=cfg.get("output_format"))
    if tool in ("queue","history"):
        return {"live":False,"saved":json.loads((DATA/(tool+".json")).read_text())}
    raise ValueError("Open the MCP-enabled Antra build on this Mac first.")

def invoke(tool,args):
    schema=TOOLS[tool]["inputSchema"]
    if not isinstance(args,dict) or set(args)-schema["properties"].keys() or set(schema["required"])-args.keys():
        raise ValueError("Invalid tool arguments")
    for key,value in args.items():
        spec=schema["properties"][key]
        if spec["type"]=="integer" and (type(value)!=int or value<0):
            raise ValueError(key)
        if spec["type"]=="string" and (not isinstance(value,str) or not value.strip() or len(value)>4096):
            raise ValueError(key)
        if key=="indices" and (not isinstance(value,list) or not value or any(type(i)!=int or i<0 for i in value)):
            raise ValueError(key)
        if ("enum" in spec and value not in spec["enum"]) or (key=="confirm" and value is not True):
            raise ValueError(key)
    offset=args.pop("offset",0)
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(1900)
        try:
            conn.connect(str(DATA/"agent/antra.sock"))
        except (FileNotFoundError,ConnectionRefusedError):
            result=saved(tool)
        else:
            conn.sendall(json.dumps(dict(tool=tool,**args)).encode()+b"\n")
            with conn.makefile("rb") as reader:
                response=json.loads(reader.readline(64*1024*1024))
            if "error" in response:
                raise ValueError(response["error"])
            result=response["result"]
            if isinstance(result,str) and result.lstrip().startswith(("{","[")):
                result=json.loads(result)
            if isinstance(result,dict) and result.get("error"):
                raise ValueError(result["error"])
    text=json.dumps(clean(result),ensure_ascii=False)
    if len(text)>24000:
        end=offset+24000
        return json.dumps({"fragment":text[offset:end],"next_offset":end if end<len(text) else None})
    return text

def dispatch(req):
    method=req.get("method")
    p=req.get("params") or {}
    if "id" not in req:
        return
    reply={"jsonrpc":"2.0","id":req["id"]}
    if method=="initialize":
        v=p.get("protocolVersion")
        versions=("2024-11-05","2025-03-26","2025-06-18","2025-11-25")
        result={"protocolVersion":v if v in versions else versions[-1],"capabilities":{"tools":{}},
                "serverInfo":{"name":"antra","version":"1.0.0"}}
    elif method=="ping":
        result={}
    elif method=="tools/list":
        result={"tools":list(TOOLS.values())}
    elif method=="tools/call":
        try:
            text=invoke(p["name"],dict(p.get("arguments") or {}))
            failed=False
        except Exception as exc:
            text=str(exc)[:500]
            failed=True
        result={"isError":failed,"content":[{"type":"text","text":text}]}
    else:
        return dict(reply,error={"code":-32601,"message":"Unknown method"})
    return dict(reply,result=result)

if __name__=="__main__":
    try:
        (DATA/"agent").mkdir(mode=0o700,parents=True,exist_ok=True)
    except OSError:
        pass
    for line in sys.stdin:
        try:
            response=dispatch(json.loads(line))
        except Exception:
            response={"jsonrpc":"2.0","id":None,"error":{"code":-32600,"message":"Invalid request"}}
        if response is not None:
            print(json.dumps(response),flush=True)
'''

if __name__=="__main__":
    install(Path.home())
