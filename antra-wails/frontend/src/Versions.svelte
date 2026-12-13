<script lang="ts">
  import { ReviewVersions } from '../wailsjs/go/main/App.js';
  export let downloading: boolean;
  let data: any = null;
  let busy = false;
  let issue = '';
  let query = '';
  let pending = '';
  let notice = '';
  $: matches = (data?.groups || []).filter((g: any) =>
    g.copies.some((r: any) => [r.title, r.artist, r.album].join(' ').toLowerCase().includes(query.toLowerCase())));

  async function review(action: string, id = '', index = 0) {
    if (downloading || busy) return;
    busy = true;
    issue = pending = notice = '';
    try {
      const result = JSON.parse(await ReviewVersions(JSON.stringify({action, id, index})));
      if (result.error) throw new Error(result.error);
      data = result;
      if (action === 'keep') notice = 'Selection saved. Other copies are archived in place.';
      if (action === 'undo') notice = 'Copies restored.';
    } catch (err) {
      issue = String(err);
    } finally {
      busy = false;
    }
  }
</script>

<section aria-label="Versions">
  <header>
    <h1>Versions</h1>
    {#if data?.undo}<button disabled={busy || downloading} on:click={() => review('undo')}>Undo last choice</button>{/if}
    <button class="primary" disabled={busy || downloading} on:click={() => review('scan')}>{busy ? 'Working…' : 'Scan library'}</button>
  </header>
  <p>Compare FLAC and ALAC copies by recording ID. Your albums stay complete unless you choose to archive copies here.</p>
  {#if downloading}<p role="status">Wait for downloads to finish before scanning.</p>{/if}
  {#if issue}<p role="alert">{issue}</p>{/if}
  {#if notice}<p role="status">{notice}</p>{/if}
  {#if data}
    <div class="filters"><strong>{matches.length} matching groups</strong>
      <input type="text" bind:value={query} aria-label="Filter versions" placeholder="Title, artist or album" />
    </div>
    <p>Highest bit depth first, then sample rate. These specs don’t measure mastering quality. Files without an ISRC or MusicBrainz recording ID are excluded.</p>
    {#if data.unreadable}<p>Unreadable files · {data.unreadable}</p>{/if}
    {#each matches as group (group.id)}
      <article>
        <header><h3>{group.copies[0].title} · {group.copies[0].artist}</h3>
          <button disabled={busy} on:click={() => { pending = ''; data = {...data, groups: data.groups.filter(g => g.id !== group.id)}; }}>Keep all</button>
        </header>
        {#if group.conflict}<p>Matching FLAC audio checksums, different recording IDs. Check the edition labels. All copies are protected.</p>{:else if !group.comparable}<p>Lengths differ by more than two seconds. Both versions are protected.</p>{/if}
        {#each group.copies as row, i}
          <div class="copy">
            <div><strong>{row.album}</strong><small>{row.path}</small>{#if group.conflict}<small>{row.key}</small>{/if}</div>
            <span>{row.bits}-bit · {row.hz/1000} kHz<small>{row.codec} · {row.seconds}s</small></span>
            <button disabled={!group.comparable || busy || downloading} on:click={() => pending = group.id + i}>Keep this</button>
          </div>
          {#if pending === group.id + i}
            <aside>Keep {row.album} and archive {group.copies.length - 1} other copies? This leaves gaps in other albums. The files stay on disk with an .antra-saved suffix. Local M3U8 links will point to this copy. External catalogs may need a rescan.
              <footer><button on:click={() => pending = ''}>Cancel</button>
                <button disabled={busy || downloading} on:click={() => review('keep', group.id, i)}>Archive other copies</button></footer>
            </aside>
          {/if}
        {/each}
      </article>
    {/each}
  {:else}
    <div class="intro"><div class="disc"></div><h2>Keep every album by default</h2><p>Scanning only reads tags. Nothing changes until you confirm a choice.</p></div>
  {/if}
</section>

<style>
  section {overflow-y:auto; padding-right:5px; min-height:0}
  header,.filters,.copy,footer {display:flex;align-items:center;gap:12px}
  h1,h3,.copy div,.filters strong {margin-right:auto;overflow-wrap:anywhere}
  h1 {letter-spacing:-1px;font-size:26px}
  h3 {font-size:15px}
  p,small,aside {color:var(--text-secondary);line-height:1.45;font-size:13px}
  small {display:block;font-size:11px;margin-top:4px}
  article,aside {background:var(--surface-color);border:1px solid var(--border-color);border-radius:15px;padding:4px 16px;margin-bottom:12px}
  .copy {border-top:1px solid var(--border-color);padding:14px 0}
  .copy span,button {white-space:nowrap; font-size:12px}
  button {border-radius:9px}
  button:disabled {opacity:.45;cursor:default}
  .primary {color:var(--bg-color);background:var(--accent-color);font-weight:650}
  aside {padding:15px;background:var(--accent-soft)}
  footer {justify-content:flex-end;margin-top:10px}
  .intro {text-align:center;padding:12vh 10px 0}
  .disc {margin:auto;width:95px;height:95px;border-radius:50%;background:radial-gradient(circle,var(--bg-color) 4%,var(--accent-color) 5% 28%,transparent 29%),repeating-radial-gradient(circle,transparent 0 2px,#0003 2px 3px),conic-gradient(#171729,#71758e,#1a1b2a,#696c83,#171729);box-shadow:24px 0 var(--accent-soft)}
</style>
