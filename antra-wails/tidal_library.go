package main

import (
	"context"
	"os/exec"
	"path/filepath"
	"time"
)

// GetTidalLibrary reads playlist metadata with the existing device session.
func (a *App) GetTidalLibrary() string {
	ctx, cancel := context.WithTimeout(a.ctx, 90*time.Second)
	defer cancel()
	command, args, dir, env, err := a.resolveBackendCommand(nil)
	if err != nil {
		return `{"error":"Could not start the Antra backend"}`
	}
	if len(args) > 0 && filepath.Base(args[0]) == "json_cli.py" {
		args[0] = filepath.Join(dir, "antra", "desktop_entry.py")
	}
	cmd := exec.CommandContext(ctx, command, append(args, "--tidal-library")...)
	cmd.Dir, cmd.Env = dir, env
	hideProcess(cmd)
	out, err := cmd.Output()
	if err != nil {
		return `{"error":"Could not load TIDAL. Check your connection and try again."}`
	}
	return parseLibraryOutput(out, "tidal_library")
}
