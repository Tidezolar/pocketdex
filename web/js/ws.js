// Persistent event WebSocket with subprotocol token auth and auto-reconnect.

import { api, getToken } from './api.js';

export class EventSocket {
  constructor({ url = null } = {}) {
    this.url = url;
    this.ws = null;
    this.closed = false;
    this.retry = 0;
    this.state = 'idle';
    this._eventListeners = new Set();
    this._stateListeners = new Set();
    this._timers = new Set();
    this._pingTimer = null;
    this._reconnectTimer = null;
  }

  on(fn) {
    this._eventListeners.add(fn);
    return () => this._eventListeners.delete(fn);
  }

  onState(fn) {
    this._stateListeners.add(fn);
    try { fn(this.state, null); } catch { /* ignore */ }
    return () => this._stateListeners.delete(fn);
  }

  _emitEvent(event) {
    for (const fn of [...this._eventListeners]) {
      try { fn(event); } catch (error) { console.error('event listener error', error); }
    }
  }

  _emitState(state, detail = '') {
    this.state = state;
    for (const fn of [...this._stateListeners]) {
      try { fn(state, detail); } catch { /* ignore */ }
    }
  }

  connect() {
    if (this.closed) return;
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) return;
    const token = getToken();
    if (!token) { this._emitState('no-token'); return; }
    const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
    const url = this.url || `${scheme}://${location.host}/api/ws`;
    let ws;
    try {
      ws = new WebSocket(url, ['pocketdex.v1', `token.${token}`]);
    } catch (error) {
      this._scheduleReconnect();
      return;
    }
    this.ws = ws;
    this._emitState(this.retry > 0 ? 'reconnecting' : 'connecting');

    ws.onopen = () => {
      if (this.ws !== ws) return;
      this.retry = 0;
      this._emitState('connected');
      this._startPing();
    };
    ws.onmessage = (message) => {
      if (this.ws !== ws) return;
      let payload;
      try { payload = JSON.parse(message.data); } catch { return; }
      if (!payload || typeof payload !== 'object') return;
      if (payload.type === 'pong') return;
      this._emitEvent(payload);
    };
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      this._stopPing();
      if (this.closed) return;
      const wasConnected = this.state === 'connected';
      this._emitState('reconnecting');
      if (wasConnected || this.retry === 0) {
        // Probe whether the token has been revoked; api.me triggers the global 401 handler.
        api.me().catch(() => {});
      }
      this._scheduleReconnect();
    };
    ws.onerror = () => {
      // onclose always follows; nothing to do here.
    };
  }

  _scheduleReconnect() {
    if (this.closed || this._reconnectTimer) return;
    const delay = Math.min(15000, 800 * Math.pow(1.7, Math.min(this.retry, 8)));
    this.retry += 1;
    this._reconnectTimer = setTimeout(() => {
      this._reconnectTimer = null;
      this.connect();
    }, delay);
  }

  _startPing() {
    this._stopPing();
    this._pingTimer = setInterval(() => {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        try { this.ws.send(JSON.stringify({ type: 'ping' })); } catch { /* ignore */ }
      }
    }, 25000);
  }

  _stopPing() {
    if (this._pingTimer) { clearInterval(this._pingTimer); this._pingTimer = null; }
  }

  send(data) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(data));
      return true;
    }
    return false;
  }

  kick() {
    // Force a fresh connection attempt after e.g. the network came back.
    if (this.closed) return;
    if (this.ws && this.ws.readyState === WebSocket.OPEN) return;
    if (this._reconnectTimer) { clearTimeout(this._reconnectTimer); this._reconnectTimer = null; }
    this.connect();
  }

  close() {
    this.closed = true;
    this._stopPing();
    if (this._reconnectTimer) { clearTimeout(this._reconnectTimer); this._reconnectTimer = null; }
    if (this.ws) {
      const ws = this.ws;
      this.ws = null;
      try { ws.close(); } catch { /* ignore */ }
    }
    this._emitState('closed');
  }
}

// Mobile browsers pause network when backgrounded; kick the socket on resume.
if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      window.dispatchEvent(new CustomEvent('pocketdex:visible'));
    }
  });
  window.addEventListener('online', () => window.dispatchEvent(new CustomEvent('pocketdex:online')));
}