// Copyright (c) 2026 DeepBeepMeep - part of WanGP, WanGP Community License 2.0 (see LICENSE.txt)
// Point at what should change: the shots concerned, a new shot between two others, and what to do. Dreamrunner does that and keeps the rest.
import { state, actions } from './app.js';
import { esc, h, icon, formatTime, count } from './ui.js';
import { segments } from './sequencer.js';
import { shotPoster } from './storyboard.js';

export function shotAt(doc, time) {
  return segments(doc, actions.take).findLast(item => item.start <= time)?.shot.id;
}

// A new shot joins the part of the shot it follows, with its template: a drawn card is no model for a shot.
function newShot(doc, position, text = '') {
  const drawn = shot => shot?.generation?.template === 'draw_svg';
  const before = doc.shots.slice(0, position).reverse().find(shot => !drawn(shot)) || doc.shots.find(shot => !drawn(shot));
  const after = doc.shots.slice(position).find(shot => !drawn(shot));
  const refShot = before || after;

  let title = 'New shot';
  let duration_s = 6.0;
  let prompt = '';
  let intent = text.trim();
  let cast = refShot?.cast ? [...refShot.cast] : [];

  if (text) {
    // 1. Try to extract explicit video prompt if present (e.g. "Video prompt EN: *...*" or "Video prompt: ...")
    const promptMatch = text.match(/(?:video\s*prompt(?:\s*(?:en|zh))?|prompt)\s*:\s*\*?([\s\S]+?)(?:\*?(?:\n\n|\n[A-Z0-9*#]|$))/i);
    if (promptMatch && promptMatch[1].trim()) {
      prompt = promptMatch[1].replace(/^\*+|\*+$/g, '').trim();
    } else {
      prompt = text.trim();
    }

    // 2. Try to extract duration (e.g. "6.0s", "6s", "0-3s ... 3-6s")
    const rangeMatches = [...text.matchAll(/(\d+(?:\.\d+)?)\s*[–-]\s*(\d+(?:\.\d+)?)\s*s/g)];
    if (rangeMatches.length > 0) {
      const maxEnd = Math.max(...rangeMatches.map(m => parseFloat(m[2])));
      if (maxEnd > 0) duration_s = Math.min(maxEnd, 10.0);
    } else {
      const durMatch = text.match(/(\d+(?:\.\d+)?)\s*s\b/i);
      if (durMatch) duration_s = Math.min(parseFloat(durMatch[1]), 10.0);
    }

    // 3. Try to extract a clean title from the text (e.g. from "*0-3s · 炙茶:*" or "炙茶 & 碎茶")
    const cleanFirstLine = text.split('\n')[0].replace(/^[*#\s\d–—\-·.]+/, '').replace(/[*:]+$/, '').trim();
    if (cleanFirstLine && cleanFirstLine.length <= 40) {
      title = cleanFirstLine;
    }
  }

  return {
    title,
    section: doc.shots[position - 1]?.section || doc.shots[position]?.section || '',
    duration_s,
    intent,
    cast,
    camera: refShot?.camera || '',
    generation: {
      template: before?.generation?.template || 'gen_video',
      settings: {
        prompt,
        aspect: doc.brief?.aspect || '16:9',
        resolution: doc.brief?.resolution || '720p'
      }
    }
  };
}

export function askForFix(ids, time = null, insertAfter, text = '') {
  const doc = state.doc, picked = new Set(ids), added = insertAfter === undefined ? [] : [insertAfter];  // added: the shot each new shot follows, null for the start
  let anchor = ids.at(-1);
  const back = h(`<div class="modal-back"><div class="modal fix-dialog" role="dialog" aria-modal="true"><h3>${time === null ? 'What should change?' : `What should change around ${esc(formatTime(time))}?`}</h3>
    <div class="fix-shots"></div>
    <textarea class="textarea" rows="3" placeholder="Make it 6 s and show her tasting the sauce. The lips do not follow the song. Her coat changes colour…"></textarea>
    <label class="fix-keep"><input type="checkbox" checked> Keep everything else as it is</label>
    <p class="fix-hint"></p>
    <div class="actions"><button class="btn ghost" data-cancel>Cancel</button><button class="btn primary" data-send></button></div></div></div>`);
  back.querySelector('textarea').value = text;
  const strip = back.querySelector('.fix-shots'), note = back.querySelector('textarea'), send = back.querySelector('[data-send]'), keep = back.querySelector('.fix-keep input');
  const gap = after => `<button class="fix-gap" data-after="${after ?? ''}" title="Insert a new shot here">${icon('plus')}</button>`;
  const fresh = after => added.map((item, index) => item === after ? `<button class="fix-shot on fix-new" data-new="${index}" title="Click to take it out again"><div class="fix-empty">${icon('plus')}</div><span>New shot</span></button>` : '').join('');
  const cards = () => gap(null) + fresh(null) + doc.shots.map((shot, index) => shot.included ? `<button class="fix-shot ${picked.has(shot.id) ? 'on' : ''}" data-shot="${shot.id}" ${shot.locked ? 'disabled title="Locked: Dreamrunner keeps it. Unlock it to have it redone."' : ''}>
    ${shotPoster(shot) ? `<img src="${shotPoster(shot)}" alt="">` : '<div class="fix-empty"></div>'}<span>${index + 1}. ${esc(shot.title || 'Untitled')}</span></button>${fresh(shot.id)}${gap(shot.id)}` : '').join('');
  const refresh = () => {
    const scroll = strip.scrollLeft;
    strip.innerHTML = cards();
    strip.scrollLeft = scroll;
    const redo = picked.size, more = added.length, scoped = (redo || more) && keep.checked;
    send.textContent = redo && more ? `Fix ${redo}, add ${more}` : more ? `Add ${count(more, 'shot')}` : redo ? `Fix ${count(redo, 'shot')}` : 'Tell Dreamrunner';
    back.querySelector('.fix-keep').hidden = !redo && !more;
    send.disabled = (!scoped || more > 0) && !note.value.trim();
    back.querySelector('.fix-hint').textContent = more && !note.value.trim() ? 'Say what the new shot shows and how long it lasts.'
      : scoped ? 'The other shots, the song and the cast stay as they are. Dreamrunner does what you ask, changes nothing else, and makes a new version. If it needs more, it tells you first.'
      : redo || more ? 'Dreamrunner may also change other shots, the song or the cast if that is what it takes, and tells you what it renders again.'
      : 'Click the shots concerned (Shift+click for a run of them), press + to insert a new shot, or just say what is wrong: Dreamrunner finds where it is.';
  };
  const close = () => back.remove();
  const submit = async () => {
    if (send.disabled) return;
    const text = note.value.trim(), where = time === null ? '' : `Around ${formatTime(time)} of the video: `, told = [];
    close();
    for (const after of [...added].sort((a, b) => doc.shots.findIndex(shot => shot.id === b) - doc.shots.findIndex(shot => shot.id === a))) {  // from the end: the positions before it hold
      const shots = state.doc.shots, position = shots.findIndex(shot => shot.id === after) + 1;
      const shotData = newShot(state.doc, position, text);
      const id = (await actions.ops([{ op: 'add_shots', position, shots: [shotData] }]))?.[0]?.shots?.[0];
      if (!id) return;
      picked.add(id);
      told.unshift(`${id} is a new shot the user inserted ${after ? `after ${after}` : 'at the start'}${shots[position] ? ` and before ${shots[position].id}` : ''}: write it from this note and shoot it.`);
    }
    const named = state.doc.shots.filter(shot => picked.has(shot.id)).map(shot => shot.id), message = [...told, text && where + text].filter(Boolean).join(' ');
    if (named.length && keep.checked) actions.direct('reshoot', message, named, { show: true });
    else actions.direct('message', `${named.length ? `${named.join(', ')}: ` : ''}${message}`, [], { show: true });
  };
  back.addEventListener('click', event => {
    if (event.target === back || event.target.closest('[data-cancel]')) return close();
    if (event.target.closest('[data-send]')) return submit();
    const insert = event.target.closest('.fix-gap'), inserted = event.target.closest('.fix-new'), card = event.target.closest('.fix-shot');
    if (insert) added.push(insert.dataset.after || null);
    else if (inserted) added.splice(+inserted.dataset.new, 1);
    else if (card) {
      const id = card.dataset.shot, order = [...strip.querySelectorAll('.fix-shot[data-shot]:not(:disabled)')].map(item => item.dataset.shot);
      if (event.shiftKey && order.includes(anchor)) {
        const [first, last] = [order.indexOf(anchor), order.indexOf(id)].sort((a, b) => a - b);
        order.slice(first, last + 1).forEach(item => picked.add(item));
      } else if (picked.has(id)) picked.delete(id);
      else picked.add(id);
      anchor = id;
    } else return;
    refresh();
  });
  back.addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.stopPropagation(); close(); }
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) submit();
  });
  note.addEventListener('input', refresh);
  keep.addEventListener('change', refresh);
  refresh();
  document.getElementById('overlay-root').append(back);
  strip.querySelector('.fix-shot.on')?.scrollIntoView({ inline: 'center', block: 'nearest' });
  note.focus();
}
