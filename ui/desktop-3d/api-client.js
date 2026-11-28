/**
 * Decoupled HTTP API client for 3D Semantic Star Map.
 * Supports Track 1 loopback daemon (http://127.0.0.1:8775) and Track 2 HTTPS Hub.
 */

let activeClient = null;

export function validateBaseUrl(rawUrl) {
  const clean = String(rawUrl || '').trim().replace(/\/+$/, '');
  if (!clean) throw new Error('Endpoint URL is required');
  const parsed = new URL(clean);
  if (parsed.protocol === 'http:') {
    if (!['127.0.0.1', 'localhost', '::1', '[::1]'].includes(parsed.hostname)) {
      throw new Error('Plain HTTP is restricted to loopback; use HTTPS for remote Hub');
    }
  } else if (parsed.protocol !== 'https:') {
    throw new Error('Endpoint URL must use http://127.0.0.1:<port> or https://<host>');
  }
  return clean;
}

export class ApiClient {
  constructor(baseUrl, token = '') {
    this.baseUrl = validateBaseUrl(baseUrl);
    this.token = String(token || '').trim();
  }

  setConfig(baseUrl, token) {
    this.baseUrl = validateBaseUrl(baseUrl);
    this.token = String(token || '').trim();
  }

  async request(path, options = {}) {
    const method = (options.method || 'GET').toUpperCase();
    const headers = { Accept: 'application/json' };
    if (this.token) {
      headers.Authorization = `Bearer ${this.token}`;
    }
    let body = undefined;
    if (options.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      body = typeof options.body === 'string' ? options.body : JSON.stringify(options.body);
    }
    const url = this.baseUrl + (path.startsWith('/') ? path : `/${path}`);
    const resp = await fetch(url, {
      method,
      headers,
      body,
      signal: options.signal,
    });
    const text = await resp.text();
    let payload = {};
    try {
      payload = text ? JSON.parse(text) : {};
    } catch {
      throw new Error(`Invalid JSON response (HTTP ${resp.status})`);
    }
    if (!resp.ok || payload.ok === false) {
      const msg = payload.message || payload.error || `HTTP ${resp.status}`;
      const err = new Error(msg);
      err.status = resp.status;
      err.code = payload.error || 'http_error';
      throw err;
    }
    return payload.result !== undefined ? payload.result : (payload.data !== undefined ? payload.data : payload);
  }

  async getHealth(signal) {
    return this.request('/v1/health', { method: 'GET', signal });
  }

  async getStatus(signal) {
    return this.request('/v1/status', { method: 'GET', signal });
  }

  async fetchGraph3D(payload = {}, signal) {
    return this.request('/api/visualize/3d', {
      method: 'POST',
      body: payload,
      signal,
    });
  }
}

export function setDefaultApiClient(client) {
  activeClient = client;
}

export async function apiRequest(path, options = {}) {
  if (!activeClient) {
    throw new Error('ApiClient is not configured yet');
  }
  return activeClient.request(path, options);
}
