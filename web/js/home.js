// Copyright (c) 2026 DeepBeepMeep - part of WanGP, WanGP Community License 2.0 (see LICENSE.txt)
// Home: start a production from its kind, or open one.
import { api } from './api.js';
import { t } from './i18n.js';
import { icon, esc, art, ago, formatDuration, menu, confirmDialog, promptDialog, toast, adviceBar, bindAdvice } from './ui.js';

export const KINDS = {
  music_video: { labelKey: 'kind_music_video', label: 'Music video', icon: 'music', descKey: 'kind_music_video_desc', hue: 'music' },
  short_film: { labelKey: 'kind_short_film', label: 'Short film', icon: 'clapper', descKey: 'kind_short_film_desc', hue: 'film' },
  ad: { labelKey: 'kind_ad', label: 'Ad', icon: 'megaphone', descKey: 'kind_ad_desc', hue: 'ad' },
  trailer: { labelKey: 'kind_trailer', label: 'Trailer', icon: 'film', descKey: 'kind_trailer_desc', hue: 'trailer' },
  story: { labelKey: 'kind_story', label: 'Illustrated story', icon: 'book', descKey: 'kind_story_desc', hue: 'story' },
  free: { labelKey: 'kind_free', label: 'Anything', icon: 'sparkles', descKey: 'kind_free_desc', hue: 'free' },
};

export function kindTiles(selected = null) {
  return Object.entries(KINDS).map(([key, kind]) => `<button class="kind ${selected === key ? 'on' : ''}" data-kind="${key}">
    <span class="kind-art" style="${art(kind.hue, 'kind')}"></span><span class="kind-icon">${icon(kind.icon)}</span><b>${esc(t(kind.labelKey))}</b><span>${esc(t(kind.descKey))}</span></button>`).join('');
}

export function renderHome(container, state, { open }) {
  const productions = state.catalog.filter(item => !item.archived), archived = state.catalog.filter(item => item.archived);
  const reason = state.directorInfo?.available ? '' : state.directorInfo?.reason;
  container.innerHTML = `<div class="home">
    <div class="hero">
      <div><h1>${esc(t('home_hero_prefix'))} <span class="gradient-text">${esc(t('home_hero_accent'))}</span> ${esc(t('home_hero_suffix'))}</h1>
      <p>${esc(t('home_hero_sub'))}</p></div>
      ${reason ? `<div class="banner" style="margin:0;max-width:420px">${icon('alert')}<span>${esc(reason)}</span></div>` : ''}
    </div>
    ${adviceBar(state.directorInfo)}
    <div class="kinds">${kindTiles()}</div>
    <div class="section-title">${icon('layers')} ${esc(t('home_your_productions'))} <span class="muted" style="text-transform:none;letter-spacing:0;font-weight:500">${productions.length || ''}</span></div>
    ${productions.length ? `<div class="productions">${productions.map(card).join('')}</div>` : `<div class="empty-state">${esc(archived.length ? t('home_empty_archived') : t('home_empty'))}</div>`}
    ${archived.length ? `<details class="archived-productions" ${state.archivedOpen ? 'open' : ''}><summary class="section-title">${icon('chevron', 'chev')} ${esc(t('home_archived'))} <span class="muted" style="text-transform:none;letter-spacing:0;font-weight:500">${archived.length}</span></summary>
      <div class="productions">${archived.map(card).join('')}</div></details>` : ''}
    <footer style="margin-top: 48px; padding-top: 24px; border-top: 1px solid var(--line); text-align: center; color: var(--muted); font-size: 13px;">
      <b>Dreamrunner Studio</b> &middot; Continuous Narrative &amp; Autonomous Directing &middot; Built upon <b>Showrunner</b> &amp; <b>Wan2GP</b> by <a href="https://github.com/deepbeepmeep/Wan2GP" target="_blank" rel="noopener" style="color: inherit; text-decoration: underline;">deepbeepmeep</a>
    </footer>
  </div>`;
  bindAdvice(container, state.directorInfo);
  const folded = container.querySelector('.archived-productions');
  if (folded) folded.ontoggle = () => state.archivedOpen = folded.open;
  const archive = async (id, archived) => {
    try { await api.archive(id, archived); toast(archived ? 'Archived.' : 'Restored.', 'ok'); } catch (error) { toast(error.message, 'error'); }
  };
  const trash = async id => {
    if (await confirmDialog({ title: 'Delete this production?', text: 'Its folder moves to the productions trash.', ok: 'Delete', danger: true })) {
      await api.trash(id);
      toast('Deleted (moved to the trash).');
    }
  };
  container.querySelectorAll('[data-kind]').forEach(button => button.onclick = async () => {
    const kindLabel = t(KINDS[button.dataset.kind].labelKey);
    const title = await promptDialog({
      title: t('home_new_title', { kind: kindLabel }),
      text: t('home_new_text'),
      placeholder: t('home_new_title', { kind: kindLabel }),
      ok: t('home_create_btn'),
    });
    if (title === null) return;
    button.disabled = true;
    try {
      const doc = await api.create(title.trim() || t('home_new_title', { kind: kindLabel }), button.dataset.kind);
      location.hash = `#/p/${doc.id}/brief`;
    } catch (error) { toast(error.message, 'error'); button.disabled = false; }
  });
  container.querySelectorAll('.prod-card').forEach(element => {
    const item = state.catalog.find(entry => entry.id === element.dataset.id);
    element.onclick = event => { if (!event.target.closest('.card-actions')) open(element.dataset.id); };
    element.querySelector('[data-archive]').onclick = () => archive(item.id, !item.archived);
    element.querySelector('[data-trash]').onclick = () => trash(item.id);
    element.querySelector('.menu-btn').onclick = event => {
      event.stopPropagation();
      menu(event.currentTarget, [
        { label: t('home_open'), icon: 'expand', action: () => open(element.dataset.id) },
        { label: t('home_rename'), icon: 'note', action: async () => {
          const item = state.catalog.find(entry => entry.id === element.dataset.id);
          const title = await promptDialog({ title: t('home_rename'), value: item?.title || '', ok: 'OK' });
          if (title?.trim()) await api.ops(element.dataset.id, [{ op: 'brief', fields: { title: title.trim() } }]);
        } },
        ...(state.catalog.find(entry => entry.id === element.dataset.id)?.latest ? [{ label: t('home_download_latest'), icon: 'download', action: () => {
          const item = state.catalog.find(entry => entry.id === element.dataset.id);
          Object.assign(document.createElement('a'), { href: api.file(item.id, item.latest, true), download: item.latest.split('/').pop() }).click();
        } }] : []),
        { label: t('home_duplicate'), icon: 'copy', action: async () => { await api.duplicate(element.dataset.id); toast('Duplicated.', 'ok'); } },
        { label: item.archived ? t('home_unarchive') : t('home_archive'), icon: item.archived ? 'undo' : 'archive', action: () => archive(item.id, !item.archived) },
        '-',
        { label: t('home_delete'), icon: 'trash', danger: true, action: () => trash(item.id) },
      ]);
    };
  });
}

function card(item) {
  const kind = KINDS[item.kind] || KINDS.free;
  const posters = item.posters || [];
  const cover = posters.length ? posters.slice(0, posters.length >= 4 ? 4 : 1).map(path => `<img loading="lazy" src="api/productions/${encodeURIComponent(item.id)}/file?path=${encodeURIComponent(path)}" alt="">`).join('')
    : `<div class="placeholder" style="${art(item.id, kind.hue)}">${icon(kind.icon)}</div>`;
  const progress = item.shots ? Math.round(100 * (item.approved || 0) / item.shots) : 0;
  return `<article class="prod-card" data-id="${esc(item.id)}">
    <div class="prod-cover ${posters.length >= 4 ? '' : 'single'}">${cover}<span class="tag stage-${item.changed_since_delivery ? 'editing' : item.stage} stage-tag">${item.changed_since_delivery ? 'Changed' : esc(t(`stage_tag_${item.stage}`))}</span>
      <div class="card-actions"><button class="btn small icon" data-archive title="${esc(item.archived ? t('home_unarchive') : t('home_archive'))}">${icon(item.archived ? 'undo' : 'archive')}</button>
        <button class="btn small icon" data-trash title="${esc(t('home_delete'))}">${icon('trash')}</button><button class="btn small icon menu-btn" title="More">${icon('more')}</button></div></div>
    <div class="prod-body"><b>${esc(item.title)}</b>
      <div class="prod-meta">${icon(kind.icon)}<span>${esc(t(kind.labelKey))}</span><span>·</span>${icon('clock')}<span>${formatDuration(item.duration_s)}</span><span>·</span><span>${esc(t('home_shots_count', { shots: item.shots }))}</span>${item.director === 'paused' ? `<span class="tag" style="margin-left:auto">${icon('pause')}${esc(t('director_paused'))}</span>` : item.director !== 'idle' ? `<span class="tag rendering" style="margin-left:auto">${icon('director')}${esc(t('director_working'))}</span>` : ''}</div>
      <div class="progress" title="${item.approved || 0} / ${item.shots}"><i style="width:${progress}%"></i></div>
      <div class="prod-meta"><span>${esc(t('home_approved', { approved: item.approved || 0, shots: item.shots }))}</span><span style="margin-left:auto">${ago(item.updated)}</span></div>
    </div></article>`;
}
