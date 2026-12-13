export class Spider {}
export const net = {
  async req(url, opts = {}) {
    const method = (opts.method || 'GET').toUpperCase();
    const res = await fetch(url, {
      method, headers: opts.headers || opts.header || {},
      body: method === 'POST' ? opts.body || opts.data : undefined,
      signal: AbortSignal.timeout(7500)
    });
    const bytes = Buffer.from(await res.arrayBuffer());
    const content = Number(opts.buffer) === 2 ? bytes.toString('base64')
      : new TextDecoder(opts.charset || 'utf-8').decode(bytes);
    return {content, code: res.status, status: res.status, url: res.url, headers: Object.fromEntries(res.headers)};
  }
};
