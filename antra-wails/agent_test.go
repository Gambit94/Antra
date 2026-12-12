package main

import (
    "context"
    "os"
    "os/exec"
    "path/filepath"
    "runtime"
    "testing"
    "time"
)

func TestQueueAgentBoundaries(t *testing.T) {
    for _, s := range []string{"file:///etc/passwd","https://tidal.com.evil.test/x","https://user@tidal.com/x","http://localhost/x","https://tidal.com:9443/x"} {
        if agentMusicLink(s) { t.Fatal(s) }
    }
    if !agentMusicLink("https://tidal.com/browse/album/123") { t.Fatal("album URL") }
    for _, name := range []string{"GetConfig","WriteFile","version_keep","version_undo","cancel","remove","sync","download","selection"} {
        if _,err:=new(App).agentCall(agentRequest{Tool:name}); err==nil { t.Fatal(name) }
    }
}

// Exercise the real Python stdio server against the Go queue in an empty home.
func TestQueueAgentRoundTrip(t *testing.T) {
    if runtime.GOOS == "windows" { t.Skip("Unix sockets") }
    home,err:=os.MkdirTemp("/tmp","antra-")
    if err!=nil { t.Fatal(err) }
    defer os.RemoveAll(home)
    t.Setenv("HOME",home)
    dir:=filepath.Join(getAppDataDir(),"agent")
    if err:=os.MkdirAll(dir,0700);err!=nil { t.Fatal(err) }
    ctx,cancel:=context.WithTimeout(context.Background(),15*time.Second)
    defer cancel()
    go new(App).serveAgent(ctx)
    for i:=0;i<100;i++ {
        if _,err:=os.Stat(filepath.Join(dir,"antra.sock"));err==nil { break }
        time.Sleep(20*time.Millisecond)
    }
    cmd:=exec.CommandContext(ctx,"python3","-B","-c",`
import subprocess, json, sys
calls=[{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}},
       {"jsonrpc":"2.0","id":2,"method":"tools/list"},
       {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"queue","arguments":{}}}]
out=subprocess.check_output([sys.executable,"-I","tools/antra_mcp.py"],input="".join(json.dumps(c)+"\n" for c in calls),text=True)
init,tools,queue=[json.loads(line)["result"] for line in out.splitlines()]
assert init["serverInfo"]["name"]=="antra" and len(tools["tools"])==31
assert not queue["isError"],queue
assert "running_id" in json.loads(queue["content"][0]["text"]),queue
`)
    cmd.Dir=".."
    if out,err:=cmd.CombinedOutput();err!=nil { t.Fatalf("%v %s",err,out) }
}
