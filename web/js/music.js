// Dreamrunner ACE-Step Music Scoring & Soundtrack Sidebar Panel
import { state, actions } from './app.js';
import { t } from './i18n.js';
import { icon, esc, formatDuration, formatTime, toast } from './ui.js';

export function mountMusic(container) {
  let doc = state.doc;

  function render() {
    doc = state.doc;
    if (!doc) {
      container.innerHTML = '<div class="muted" style="padding:16px">No production open.</div>';
      return;
    }

    const brief = doc.brief || {};
    const cue = brief.cue_sheet || {};
    const soundtrackTrack = (doc.edit?.audio_tracks || []).find(t => t.role === 'score' || t.role === 'music');
    const soundtrackPath = (typeof brief.soundtrack === 'string' ? brief.soundtrack : brief.soundtrack?.path)
      || soundtrackTrack?.path
      || null;
    const isGenerating = state.live?.running && state.live?.task === 'score';

    // Calculate total duration from shots
    const totalDuration = (doc.shots || []).reduce((acc, s) => acc + (parseFloat(s.duration_s) || 4.0), 0.0);
    const targetDur = cue.duration_s || Math.max(4.0, Math.round(totalDuration * 10) / 10);
    const soundtrackDuration = soundtrackTrack?.duration_s || targetDur;
    const bpm = cue.bpm || 95;
    const key = cue.key || cue.keyscale || 'E minor';
    const genre = cue.genre || 'Cinematic Neo-Classical';
    const tags = cue.tags || cue.overall_prompt || `${genre}, ${bpm} BPM, Acoustic Grand Piano, Warm Orchestral Strings, Emotional Cello Solo, Ambient Reverb, High Fidelity`;
    const lyricsCues = cue.lyrics_cues || '[Instrumental Score]\n[Intro: Atmosphere]\n(Soft piano and gentle string atmosphere)\n[Movement 1: Tension]\n(Cello staccato with subtle rhythmic pulse)\n[Movement 2: Climax]\n(Full orchestral strings swell to emotional peak)\n[Outro: Resolution]\n(Fading piano decay, warm room reverb)';
    const soundtrackExt = soundtrackPath ? (soundtrackPath.toLowerCase().endsWith('.wav') ? 'WAV' : 'MP3') : 'MP3';
    const soundtrackFilename = soundtrackPath ? soundtrackPath.split('/').pop().replace(/-[0-9a-f]{6}(\.\w+)$/, '$1') : 'soundtrack.mp3';

    container.innerHTML = `<div class="panel music-panel" style="padding:14px;display:flex;flex-direction:column;gap:12px;overflow-y:auto;height:100%">
      <div class="row" style="align-items:center;justify-content:space-between">
        <h3 style="margin:0;font-size:14px;display:flex;align-items:center;gap:6px">
          ${icon('music')} ${esc(t('music_title'))}
        </h3>
        <span class="chip ${soundtrackPath ? 'ok' : 'todo'}" style="font-size:11px">
          ${soundtrackPath ? 'Score Active' : 'Not Generated'}
        </span>
      </div>

      <!-- Pipeline Stages Overview -->
      <div style="background:var(--surface-2);border:1px solid var(--line-strong);border-radius:10px;padding:10px 12px;font-size:11.5px;display:flex;flex-direction:column;gap:4px">
        <div style="font-weight:600;color:var(--muted);margin-bottom:2px">6-STAGE SOUNDTRACK PIPELINE:</div>
        <div class="row" style="gap:6px"><span class="mono" style="color:var(--accent)">1. Brief:</span><span>Define soundtrack genre, BPM, mood</span></div>
        <div class="row" style="gap:6px"><span class="mono" style="color:var(--accent)">2. Plan:</span><span>Director drafts timeline Cue Sheet</span></div>
        <div class="row" style="gap:6px"><span class="mono" style="color:var(--accent)">3. Review:</span><span>Inspect & refine music parameters</span></div>
        <div class="row" style="gap:6px"><span class="mono" style="color:var(--accent)">4. Shoot:</span><span>PIKA H3 renders clean diegetic foley</span></div>
        <div class="row" style="gap:6px"><span class="mono" style="color:var(--accent)">5. Edit:</span><span>Continuous ACE-Step score + sidechain duck</span></div>
        <div class="row" style="gap:6px"><span class="mono" style="color:var(--accent)">6. Deliver:</span><span>Separate video & BGM downloads</span></div>
      </div>

      <!-- Active Soundtrack Playback & Download -->
      ${soundtrackPath ? `
      <div style="background:var(--surface-2);border:1px solid var(--line-strong);border-radius:10px;padding:10px;display:flex;flex-direction:column;gap:8px">
        <div class="row" style="justify-content:space-between;align-items:center">
          <b>Active Soundtrack</b>
          <span class="muted" style="font-size:11px">${formatDuration(soundtrackDuration)} · ${bpm} BPM · ${esc(key)}</span>
        </div>
        <audio controls src="${actions.file(soundtrackPath)}" style="width:100%;height:32px"></audio>
        <div class="row" style="gap:6px">
          <a class="btn primary small grow" href="${actions.file(soundtrackPath, true)}" download="${esc(soundtrackFilename)}" title="Download continuous background score directly">
            ${icon('download')} Download BGM (${soundtrackExt})
          </a>
        </div>
      </div>` : ''}

      <!-- ACE-Step Parameters & Cue Sheet -->
      <div style="display:flex;flex-direction:column;gap:8px">
        <div class="label" style="margin:0">${icon('target')} ACE-Step 1.5 Parameters (ComfyUI Audio Workflow)</div>

        <label class="col" style="gap:4px">
          <span class="muted" style="font-size:11.5px">Tags Prompt (Style, Instruments, Vibe):</span>
          <textarea class="textarea" id="music-tags" rows="3" style="font-size:12px">${esc(tags)}</textarea>
        </label>

        <label class="col" style="gap:4px">
          <span class="muted" style="font-size:11.5px">Instrumental / Movement Cues:</span>
          <textarea class="textarea mono" id="music-cues" rows="4" style="font-size:11.5px">${esc(lyricsCues)}</textarea>
        </label>

        <div class="row" style="gap:8px">
          <label class="col grow" style="gap:4px">
            <span class="muted" style="font-size:11.5px">BPM:</span>
            <input class="input" id="music-bpm" type="number" min="60" max="160" value="${bpm}" style="width:100%">
          </label>
          <label class="col grow" style="gap:4px">
            <span class="muted" style="font-size:11.5px">Key Scale:</span>
            <select class="select" id="music-key" style="width:100%">
              ${['E minor', 'A minor', 'D minor', 'C major', 'G major', 'F minor', 'B minor', 'F# minor', 'D major', 'A major'].map(k => `
                <option value="${k}" ${k.toLowerCase() === (key || '').toLowerCase() ? 'selected' : ''}>${k}</option>
              `).join('')}
            </select>
          </label>
          <label class="col" style="gap:4px;width:75px">
            <span class="muted" style="font-size:11.5px">Duration:</span>
            <input class="input" id="music-duration" type="number" min="5" max="600" value="${Math.round(targetDur)}" style="width:100%">
          </label>
        </div>
      </div>

      <!-- Action Buttons -->
      <div class="row" style="gap:8px;margin-top:auto;padding-top:12px;border-top:1px solid var(--line)">
        <button class="btn small" id="save-cue" title="Save modified parameters to production plan">
          ${esc(t('music_save'))}
        </button>
        <button class="btn primary small grow" id="generate-score" ${isGenerating ? 'disabled' : ''}>
          ${isGenerating ? '<span class="spinner"></span> Composing...' : `${icon('sparkles')} ${esc(t('music_generate'))}`}
        </button>
      </div>

      ${isGenerating ? `
      <div style="font-size:11.5px;color:var(--muted);display:flex;align-items:center;gap:6px">
        <span class="spinner" style="width:12px;height:12px"></span>
        <span>${esc(state.live?.status || 'Diffusing continuous musical score...')}</span>
      </div>` : ''}
    </div>`;

    container.querySelector('#save-cue')?.addEventListener('click', async () => {
      const updatedCue = {
        ...cue,
        tags: container.querySelector('#music-tags').value.trim(),
        lyrics_cues: container.querySelector('#music-cues').value.trim(),
        bpm: parseInt(container.querySelector('#music-bpm').value, 10) || 95,
        key: container.querySelector('#music-key').value,
        keyscale: container.querySelector('#music-key').value,
        duration_s: parseFloat(container.querySelector('#music-duration').value) || targetDur
      };
      await actions.ops([{ op: 'brief', fields: { cue_sheet: updatedCue } }]);
      toast('ACE-Step parameters saved to production.', 'ok');
    });

    container.querySelector('#generate-score')?.addEventListener('click', async () => {
      const updatedCue = {
        ...cue,
        tags: container.querySelector('#music-tags').value.trim(),
        lyrics_cues: container.querySelector('#music-cues').value.trim(),
        bpm: parseInt(container.querySelector('#music-bpm').value, 10) || 95,
        key: container.querySelector('#music-key').value,
        keyscale: container.querySelector('#music-key').value,
        duration_s: parseFloat(container.querySelector('#music-duration').value) || targetDur
      };
      await actions.ops([{ op: 'brief', fields: { cue_sheet: updatedCue } }]);
      actions.direct('score');
    });
  }

  render();
  return {
    update(newDoc) {
      doc = newDoc;
      render();
    }
  };
}
