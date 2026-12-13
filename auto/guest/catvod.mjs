export class Spider {}
export const net = {
  async req(url, opts = {}) {
    const method = (opts.method || 'GET').toUpperCase();
    const res = await fetch(url, {
      method, headers: opts.headers || opts.header || {},
      body: method === 'POST' ? opts.body || opts.data : undefined,
      signal: AbortSignal.timeout(7500)
    });
    const content = await res.text();
    return {content, code: res.status, headers: Object.fromEntries(res.headers)};
  }
};
