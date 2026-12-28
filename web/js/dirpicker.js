// Directory picker bottom sheet for choosing a project folder on the server.

import { api } from './api.js';
import { esc, htmlToElement, icon, openSheet, toast } from './ui.js';

export function openDirPicker({ startPath = null, title = '选择项目目录', onSelected }) {
  const body = htmlToElement(`
    <div class="dir-picker">
      <div class="dir-current">
        <div class="dir-current-name"></div>
        <code class="dir-current-path"></code>
      </div>
      <div class="dir-list"></div>
      <div class="dir-foot">
        <button class="btn btn-ghost" type="button" data-act="parent">上一级</button>
        <button class="btn btn-primary" type="button" data-act="pick">选择当前目录</button>
      </div>
    </div>`);
  const nameEl = body.querySelector('.dir-current-name');
  const pathEl = body.querySelector('.dir-current-path');
  const listEl = body.querySelector('.dir-list');
  const parentBtn = body.querySelector('[data-act="parent"]');
  let current = null;
  let sheet = null;

  async function load(path) {
    listEl.innerHTML = '<div class="list-loading"><span class="spinner"></span>读取目录…</div>';
    try {
      const data = await api.dirs(path);
      current = data;
      nameEl.textContent = data.name || '/';
      pathEl.textContent = data.path || '';
      parentBtn.disabled = !data.parent;
      if (!data.dirs || !data.dirs.length) {
        listEl.innerHTML = '<div class="empty-mini">没有可进入的子目录</div>';
      } else {
        listEl.innerHTML = data.dirs.map((dir) => `
          <button class="dir-item" type="button" data-path="${esc(dir.path)}">
            ${icon('folder', 18)}<span class="dir-name">${esc(dir.name)}</span>${icon('right', 16)}
          </button>`).join('');
      }
    } catch (error) {
      current = null;
      listEl.innerHTML = `<div class="empty-mini">${esc(error.message || '读取目录失败')}</div>`;
    }
  }

  listEl.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-path]');
    if (btn) load(btn.dataset.path);
  });
  parentBtn.addEventListener('click', () => { if (current && current.parent) load(current.parent); });
  body.querySelector('[data-act="pick"]').addEventListener('click', async () => {
    if (!current) return;
    try {
      await onSelected(current.path);
      if (sheet) sheet.close();
    } catch (error) {
      toast(error.message || '操作失败', 'error');
    }
  });

  sheet = openSheet({ title, body, className: 'dir-sheet' });
  load(startPath);
  return sheet;
}