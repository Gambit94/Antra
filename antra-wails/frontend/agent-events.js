// Svelte script preprocessor for the optional desktop agent event listener.
// Keep the listener inside the existing onMount so it shares the player and queue.
const listener = String.raw`
    EventsOn("antra-agent", async ({tool, kind, path, index, format}: any) => {
      if (tool === 'open') {
        if (kind === 'versions') { activeTab = 'versions'; return; }
        if (!['tab.url','tab.artist','tab.library','tab.discover','win.music','win.history',
              'win.analyzer','win.availability','win.themes','win.folder','win.settings'].includes(kind)) return;
        await buildPaletteCommands().find(c => c.id === kind)?.run();
      } else if (tool === 'format' && ['lossless','alac','aac','mp3'].includes(format)) {
        await setParentFormat(format);
      } else if (tool === 'player') {
        if (kind === 'pause') pauseLibraryPlayer();
        if (kind === 'next') await playNextTrack();
        if (kind === 'previous') await playPreviousTrack();
        if (kind === 'resume' && audioEl?.paused && currentPlayerTrack) await togglePlayback();
        if (kind === 'play') {
          await openDownloadedMusic();
          const release = [...downloadedLibrary.albums, ...downloadedLibrary.playlists]
            .find(r => r.relative_path === path);
          if (!release) return;
          await openDownloadedRelease(release);
          if (downloadedSelectedRelease?.relative_path === path && downloadedSelectedRelease?.tracks?.[index])
            await playDownloadedTrack(index);
        }
      }
    });
`

export const agentEvents = {
  script({ content, filename }) {
    if (!filename?.replaceAll('\\', '/').endsWith('/src/App.svelte')) return
    const hook = 'EventsOn("backend-event", handleEvent);'
    if (!content.includes(hook)) throw new Error('Antra event registration hook missing')
    return { code: content.replace(hook, hook + listener) }
  }
}
