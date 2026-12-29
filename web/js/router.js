// Hash based router helpers.

export function parseRoute() {
  const raw = (location.hash || '').replace(/^#\/?/, '');
  const index = raw.indexOf('?');
  const path = index >= 0 ? raw.slice(0, index) : raw;
  const query = index >= 0 ? raw.slice(index + 1) : '';
  const params = {};
  for (const [key, value] of new URLSearchParams(query)) params[key] = value;
  return { path: path.replace(/\/+$/, ''), params };
}

export function navigate(path, { replace = false } = {}) {
  const target = path.startsWith('#') ? path : `#${path.startsWith('/') ? path : `/${path}`}`;
  if (location.hash === target) return;
  if (replace) location.replace(target);
  else location.hash = target;
}

export function chatUrl(id) {
  return `#/chat?id=${encodeURIComponent(id)}`;
}

export function projectUrl(path) {
  return `#/project?path=${encodeURIComponent(path)}`;
}

export function newChatUrl(cwd) {
  return `#/new?cwd=${encodeURIComponent(cwd)}`;
}

export function filesUrl(path) {
  return `#/files?path=${encodeURIComponent(path)}`;
}

export function fileUrl(path) {
  return `#/file?path=${encodeURIComponent(path)}`;
}