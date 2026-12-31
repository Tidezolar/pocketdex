// Theme preference: system / light / dark stored in localStorage.

const KEY = 'podex.theme';
const LEGACY_KEY = 'pocketdex.theme';
try {
  if (!localStorage.getItem(KEY) && localStorage.getItem(LEGACY_KEY)) {
    localStorage.setItem(KEY, localStorage.getItem(LEGACY_KEY));
  }
} catch { /* private mode */ }
const media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;

export function getThemePref() {
  try { return localStorage.getItem(KEY) || 'system'; } catch { return 'system'; }
}

export function resolveTheme(pref = getThemePref()) {
  if (pref === 'light' || pref === 'dark') return pref;
  return media && media.matches ? 'light' : 'dark';
}

export function applyTheme(pref = getThemePref()) {
  const resolved = resolveTheme(pref);
  document.documentElement.dataset.theme = resolved;
  document.documentElement.dataset.themePref = pref;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', resolved === 'light' ? '#f7f8fa' : '#0b0c0e');
  return resolved;
}

export function setThemePref(pref) {
  try { localStorage.setItem(KEY, pref); } catch { /* ignore */ }
  return applyTheme(pref);
}

export function initTheme() {
  applyTheme();
  if (media) {
    const listener = () => { if (getThemePref() === 'system') applyTheme('system'); };
    if (media.addEventListener) media.addEventListener('change', listener);
    else if (media.addListener) media.addListener(listener);
  }
}