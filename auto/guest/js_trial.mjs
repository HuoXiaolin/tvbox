import {pathToFileURL} from 'node:url';

async function test() {
  const mod = (await import(pathToFileURL(process.argv[2]))).default;
  const spider = typeof mod === 'function' ? new mod() : mod;
  const call = async (method, ...args) => {
    try {
      const v = await spider[method](...args);
      return typeof v === 'string' ? JSON.parse(v) : v || {};
    } catch { return {}; }
  };
  await call('init', '');
  const home = await call('homeContent', false);
  const rows = [...(home.list || [])];
  if (rows.length < 3) rows.push(...((await call('homeVideoContent')).list || []));
  if (rows.length < 3 && home.class?.[0]) {
    rows.push(...((await call('categoryContent', home.class[0].type_id, '1', false, {})).list || []));
  }
  if (!rows.length) rows.push(...((await call('searchContent', '纪录片', false, '1')).list || []));
  if (!rows.length) return {reason: 'noCatalog'};
  const examples = [];
  for (const id of [...new Set(rows.map(x => x.vod_id).filter(Boolean))].slice(0, 5)) {
    const item = (await call('detailContent', [String(id)])).list?.[0];
    if (!item?.vod_play_url) continue;
    const flags = String(item.vod_play_from || '').split('$$$');
    const choices = [];
    for (const [j, group] of item.vod_play_url.split('$$$').slice(0, 2).entries()) {
      const raw = group.split('#')[0];
      const val = raw.slice(raw.indexOf('$') + 1);
      const p = await call('playerContent', flags[j] || '', val, []);
      if (Number(p.parse || 0) || Number(p.jx || 0) || p.drm) continue;
      const url = p.url || (/\.(m3u8|mp4)(\?|$)/i.test(val) ? val : '');
      if (typeof url === 'string' && /^https?:\/\//.test(url)) {
        const headers = {};
        for (const k of ['User-Agent', 'Referer']) if (p.header?.[k]) headers[k] = p.header[k];
        choices.push({url, headers});
      }
    }
    if (choices.length) examples.push(choices);
    if (examples.length === 3) break;
  }
  return {examples};
}
const answer = await test().catch(() => ({reason: 'runtimeError'}));
process.stdout.write('\nTVBOX_TRIAL=' + JSON.stringify(answer) + '\n', () => process.exit(0));
