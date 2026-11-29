// web/api.js
// Real HTTP client for Uncle Gus M1 API + URL search param detection for `?mock=1`.
// Uses relative URLs ("api/state", "api/history", "api/chat", "api/health") so it works
// when served from "/" by the FastAPI backend.

import { createMockAdapter } from './mock.js';

/**
 * Determine whether mock mode (`?mock=1`) is enabled in a search string.
 */
export function isMockEnabled(searchString = '') {
  if (typeof searchString !== 'string' || !searchString) return false;
  const params = new URLSearchParams(searchString.startsWith('?') ? searchString : `?${searchString}`);
  return params.get('mock') === '1';
}

/**
 * Extract readable error message from FastAPI 422 `{"detail": ...}` or generic error.
 */
export function formatApiErrorDetail(body, fallbackMessage = 'Request failed') {
  if (!body || typeof body !== 'object') return fallbackMessage;
  const { detail } = body;
  if (typeof detail === 'string' && detail.trim()) {
    return detail.trim();
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0];
    if (typeof first === 'string') return first;
    if (first && typeof first.msg === 'string') {
      return first.msg;
    }
  }
  return fallbackMessage;
}

/**
 * Create a real HTTP API adapter talking to `api/*`.
 */
// Must exceed the backend's GUS_LLM_TIMEOUT (default 30s) so a slow LLM reply is not aborted.
export const CHAT_TIMEOUT_MS = 35000;

export function createHttpAdapter({
  baseUrl = '',
  fetchFn = (...args) => globalThis.fetch(...args),
  timeoutMs = 15000,
} = {}) {
  const prefix = baseUrl ? baseUrl.replace(/\/+$/, '') + '/' : '';

  async function requestJson(relativePath, options = {}, requestTimeoutMs = timeoutMs) {
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const timer = controller && requestTimeoutMs > 0
      ? setTimeout(() => controller.abort(), requestTimeoutMs)
      : null;

    try {
      const response = await fetchFn(`${prefix}${relativePath}`, {
        ...options,
        headers: {
          Accept: 'application/json',
          ...(options.body ? { 'Content-Type': 'application/json' } : {}),
          ...(options.headers || {}),
        },
        signal: controller ? controller.signal : undefined,
      });

      let data = null;
      const contentType = response.headers?.get?.('content-type') || '';
      if (contentType.includes('application/json')) {
        try {
          data = await response.json();
        } catch {
          data = null;
        }
      } else {
        try {
          const text = await response.text();
          data = text ? JSON.parse(text) : null;
        } catch {
          data = null;
        }
      }

      if (!response.ok) {
        const err = new Error(
          formatApiErrorDetail(data, `HTTP ${response.status} (${response.statusText || 'Error'})`)
        );
        err.status = response.status;
        err.body = data;
        throw err;
      }

      return data;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  return {
    isMock: false,

    async getState() {
      return requestJson('api/state', { method: 'GET' });
    },

    async getHistory() {
      return requestJson('api/history', { method: 'GET' });
    },

    async sendChat(payload) {
      return requestJson('api/chat', {
        method: 'POST',
        body: JSON.stringify(payload),
      }, CHAT_TIMEOUT_MS);
    },

    async getHealth() {
      return requestJson('api/health', { method: 'GET' });
    },

    // ---- M3B: planning, invites and the action ledger -----------------------

    async getPlan() {
      return requestJson('api/plan', { method: 'GET' });
    },

    async addGuest({ name, email = null, dish = null } = {}) {
      return requestJson('api/plan/guests', {
        method: 'POST',
        body: JSON.stringify({ name, email, dish }),
      });
    },

    async assignDish(guestId, dish) {
      return requestJson('api/plan/dishes', {
        method: 'POST',
        body: JSON.stringify({ guest_id: guestId, dish }),
      });
    },

    async removeGuest(guestId) {
      return requestJson(`api/plan/guests/${encodeURIComponent(guestId)}`, {
        method: 'DELETE',
      });
    },

    async sendInvites() {
      return requestJson('api/invites/send', {
        method: 'POST',
        body: JSON.stringify({}),
      });
    },

    async getActions() {
      return requestJson('api/actions', { method: 'GET' });
    },
  };
}

/**
 * Factory returning either the mock adapter (when `?mock=1`) or the real HTTP adapter.
 */
export function createApiClient({
  search = typeof globalThis.location !== 'undefined' ? globalThis.location.search : '',
  fetchFn,
  mockOptions,
} = {}) {
  if (isMockEnabled(search)) {
    return createMockAdapter(mockOptions);
  }
  return createHttpAdapter({ fetchFn });
}
