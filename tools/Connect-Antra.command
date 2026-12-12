#!/usr/local/bin/python3
"""Register a local Antra server without replacing existing client preferences."""
import json
import os
from pathlib import Path
import shutil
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
    source=Path(__file__).resolve().with_name(server.name)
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
    save(server,source.read_text())
    for path,data in changes.items():
        save(path,data)
    print("Antra configured. Restart Claude Desktop, Claude Code and Codex, then ask for Antra status.")

if __name__=="__main__":
    install(Path.home())
