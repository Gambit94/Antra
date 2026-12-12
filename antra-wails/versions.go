package main

import (
	"bytes"
	"context"
	"errors"
	"os/exec"
	"sync"
	"time"
)

var versionLock sync.Mutex

// ReviewVersions accepts a group fingerprint and row index, never a filesystem path.
func (a *App) ReviewVersions(request string) (string, error) {
	if !versionLock.TryLock() {
		return "", errors.New("a review is already running")
	}
	defer versionLock.Unlock()
	if a.backendBusy() {
		return "", errors.New("wait for downloads to finish")
	}
	command, err := ensureBundledBackend()
	if err != nil {
		return "", err
	}
	ctx, cancel := context.WithTimeout(a.ctx, 30*time.Minute)
	defer cancel()
	cmd := exec.CommandContext(ctx, command, "--config", getConfigPath(), "--review-versions")
	cmd.Stdin = bytes.NewBufferString(request)
	hideProcess(cmd)
	out, err := cmd.Output()
	return string(out), err
}
