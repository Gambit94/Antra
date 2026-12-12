package main

import (
    "context"
    "encoding/json"
    "errors"
    "io"
    "net"
    "net/url"
    "os"
    "path/filepath"
    "runtime"
    "strings"
    "time"

    wailsRuntime "github.com/wailsapp/wails/v2/pkg/runtime"
)

// Private, local socket. The stdio connector opts in by creating a private directory.
// The server never binds a network port or accepts arbitrary Wails method names.
func (a *App) serveAgent(ctx context.Context) {
    if runtime.GOOS == "windows" { return }
    dir := filepath.Join(getAppDataDir(), "agent")
    path := filepath.Join(dir, "antra.sock")
    for {
        info, err := os.Lstat(dir)
        if err == nil && info.IsDir() && info.Mode().Perm() == 0700 { break }
        select {
        case <-ctx.Done(): return
        case <-time.After(3*time.Second):
        }
    }
    if info, err := os.Lstat(path); err == nil {
        if info.Mode()&os.ModeSocket == 0 { return }
        c, err := net.DialTimeout("unix",path,time.Second)
        if err == nil { c.Close(); return }
        if os.Remove(path) != nil { return }
    }
    listener, err := net.Listen("unix",path)
    if err != nil { return }
    defer listener.Close()
    go func(){ <-ctx.Done(); listener.Close() }()
    slots := make(chan struct{}, 5)
    for {
        c, err := listener.Accept()
        if err != nil { return }
        slots <- struct{}{}
        go func(conn net.Conn) {
            defer func(){ conn.Close(); <-slots; _ = recover() }()
            conn.SetDeadline(time.Now().Add(32*time.Minute))
            var r agentRequest
            if json.NewDecoder(io.LimitReader(conn, 1<<20)).Decode(&r) != nil { return }
            v, err := a.agentCall(r)
            enc := json.NewEncoder(conn)
            if err != nil { enc.Encode(map[string]string{"error":err.Error()}); return }
            enc.Encode(map[string]any{"result":v})
        }(c)
    }
}

type agentRequest struct {
    Tool, Query, Kind, Source, Region, Genre, Title, ID, Path, URL, Format string
    Index *int
    Indices []int
    Confirm bool
}

func agentMusicLink(raw string) bool {
    u, err := url.Parse(raw)
    if err != nil || u.Scheme != "https" || u.User != nil || u.Port() != "" || len(u.Path)<2 { return false }
    switch strings.ToLower(u.Hostname()) {
    case "tidal.com","www.tidal.com","listen.tidal.com","music.apple.com","open.spotify.com","www.qobuz.com","play.qobuz.com","open.qobuz.com":
        return true
    }
    return false
}

func (a *App) agentCall(r agentRequest) (any,error) {
    invalid := errors.New("unsupported Antra operation or invalid arguments")
    if r.Source == "" { r.Source="apple" }
    if r.Region == "" { r.Region="us" }
    if r.Kind == "" { r.Kind="song" }
    switch r.Tool {
    case "open","player","format":
        if r.Tool=="format" && !r.Confirm { return nil,invalid }
        if r.Tool=="player" && r.Kind=="play" {
            if !filepath.IsLocal(r.Path) || r.Index==nil || *r.Index<0 { return nil,invalid }
            if _,err:=resolveLibraryPath(a.GetConfig().DownloadPath,r.Path);err!=nil { return nil,err }
        }
        wailsRuntime.EventsEmit(a.ctx,"antra-agent",map[string]any{
            "tool":r.Tool,"kind":r.Kind,"path":r.Path,"index":r.Index,"format":r.Format})
        return "sent to Antra window",nil
    case "export":
        if !agentMusicLink(r.URL) { return nil,invalid }
        if _,ok:=exportFormatExtensions[r.Format]; !ok { return nil,invalid }
        return a.ExportPlaylist(r.URL,r.Format,"Playlist"),nil
    case "status":
        cfg:=a.GetConfig()
        return map[string]any{"live":true,"version":a.GetAppVersion(),"busy":a.backendBusy(),"format":cfg.OutputFormat,"folder":cfg.DownloadPath,"library_mode":cfg.LibraryMode,"lyrics":cfg.FetchLyrics,"theme":cfg.Theme},nil
    case "queue": return a.GetQueue(),nil
    case "history": return a.GetHistory(),nil
    case "library": return a.GetDownloadedMusicLibrary(),nil
    case "release","analyze","lyrics":
        root:=a.GetConfig().DownloadPath
        if root=="" || !filepath.IsLocal(r.Path) { return nil,invalid }
        p,err:=resolveLibraryPath(root,r.Path)
        if err!=nil { return nil,err }
        if r.Tool=="release" { return a.GetDownloadedRelease(r.Path),nil }
        switch strings.ToLower(filepath.Ext(p)) {
        case ".flac",".m4a",".mp3",".wav",".aac",".ogg",".opus",".alac":
        default: return nil,invalid
        }
        if r.Tool=="lyrics" { return a.GetTrackLyrics(p),nil }
        return a.AnalyzeAudio(p),nil
    case "connected_library":
        switch r.Source {
        case "tidal": return a.GetTidalLibrary(),nil
        case "spotify": return a.GetSpotifyLibrary(),nil
        case "apple": return a.GetAppleMusicLibrary(),nil
        }
    case "search","genres","discover":
        if r.Source!="apple" && r.Source!="spotify" { return nil,invalid }
        if r.Tool=="genres" { return a.GetDiscoveryGenres(r.Region,r.Source),nil }
        if r.Tool=="discover" { return a.GetDiscoveryData(r.Region,r.Genre,"",r.Source),nil }
        if strings.TrimSpace(r.Query)=="" { return nil,invalid }
        if r.Kind=="artist" { return a.SearchArtists(r.Query,r.Source),nil }
        if r.Kind=="album" || r.Kind=="song" { return a.SearchCatalog(r.Query,r.Kind,r.Source),nil }
    case "preview","availability","discography","download":
        if !agentMusicLink(r.URL) { return nil,invalid }
        switch r.Tool {
        case "preview": return a.PreviewRelease(r.URL),nil
        case "availability": return a.GetAlbumAvailability(r.URL),nil
        case "discography": return a.GetArtistDiscography(r.URL),nil
        case "download": return a.EnqueueDownload([]string{r.URL},r.Title)
        }
    case "selection":
        if r.ID=="" || len(r.Indices)==0 { return nil,invalid }
        return a.EnqueuePreviewSelection(r.ID,r.Indices,r.Title)
    case "resume": return a.ResumeQueue(),nil
    case "retry": return a.RetrySavedJob(r.ID),nil
    case "rename": a.SetQueueItemTitle(r.ID,r.Title); return "renamed",nil
    case "remove":
        if r.Confirm { return "removed",a.RemoveQueueItem(r.ID) }
    case "cancel":
        if r.Confirm { a.CancelDownload(); return "cancellation requested",nil }
    case "sync":
        if r.Confirm { return a.RunAutoSync(),nil }
    case "version_scan": return a.ReviewVersions(`{"action":"scan"}`)
    case "version_keep":
        if r.Confirm && r.Index!=nil && r.ID!="" {
            b,_:=json.Marshal(map[string]any{"action":"keep","id":r.ID,"index":*r.Index})
            return a.ReviewVersions(string(b))
        }
    case "version_undo":
        if r.Confirm { return a.ReviewVersions(`{"action":"undo"}`) }
    case "health":
        switch r.Source {
        case "tidal": return a.CheckSourceHealth("hifi"),nil
        case "apple","qobuz": return a.CheckSourceHealth(r.Source),nil
        }
    case "network": return a.DiagnoseNetwork(),nil
    }
    return nil,invalid
}
