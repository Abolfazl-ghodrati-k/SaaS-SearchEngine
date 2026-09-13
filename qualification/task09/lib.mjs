import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import os from 'node:os';
import { performance } from 'node:perf_hooks';

export const here = path.dirname(new URL(import.meta.url).pathname.replace(/^\/(.:)/, '$1'));
export const repo = path.resolve(here, '../..');
export const osUrl = process.env.OPENSEARCH_URL || 'http://127.0.0.1:9200';
export const apiUrl = process.env.SEARCH_API_URL || 'http://127.0.0.1:8090';
export const indexName = process.env.TASK09_INDEX || 'task09-items-g0001';
export const runDir = process.env.TASK09_RUN_DIR || path.join(here, 'results', new Date().toISOString().replace(/[:.]/g, '-'));
fs.mkdirSync(runDir, { recursive: true });

export function readJson(p) { return JSON.parse(fs.readFileSync(p, 'utf8')); }
export function writeJson(name, value) { fs.writeFileSync(path.join(runDir, name), JSON.stringify(value, null, 2) + '\n'); }
export function hash(value) { return crypto.createHash('sha256').update(typeof value === 'string' ? value : JSON.stringify(value)).digest('hex'); }
export async function http(method, route, body, timeoutMs = 30000) {
  const start = performance.now();
  const response = await fetch(`${osUrl}${route}`, { method, headers: body === undefined ? {} : { 'content-type': route.endsWith('_bulk') ? 'application/x-ndjson' : 'application/json' }, body: body === undefined ? undefined : typeof body === 'string' ? body : JSON.stringify(body), signal: AbortSignal.timeout(timeoutMs) });
  const text = await response.text();
  let data; try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!response.ok) { const e = new Error(`${method} ${route}: ${response.status} ${text.slice(0, 500)}`); e.status = response.status; e.data = data; throw e; }
  return { data, status: response.status, ms: performance.now() - start, headers: Object.fromEntries(response.headers) };
}
export async function bulk(actions) {
  const body = actions.map(x => JSON.stringify(x)).join('\n') + '\n';
  const r = await http('POST', '/_bulk?refresh=false', body, 120000);
  if (r.data.errors) throw new Error(JSON.stringify(r.data.items.filter(x => Object.values(x)[0].error).slice(0, 3)));
  return r;
}
export function percentile(sorted, p) { if (!sorted.length) return null; return sorted[Math.min(sorted.length - 1, Math.ceil(p * sorted.length) - 1)]; }
export function systemSpec() { return { platform: process.platform, release: os.release(), arch: os.arch(), cpus: os.cpus().map(x => x.model), logical_cpu_count: os.cpus().length, total_memory_bytes: os.totalmem(), node: process.version }; }
export function clone(x) { return structuredClone(x); }
export function offerPredicate({ maxPrice = 1300, currency = 'USD', scale = 2, excludedSeller } = {}) {
  const filter = [
    { term: { 'offers.lifecycle': 'active' } }, { term: { 'offers.commercial_eligible': true } },
    { term: { 'offers.market': 'market-1' } }, { term: { 'offers.currency': currency } },
    { term: { 'offers.amount_scale': scale } }, { range: { 'offers.commercial_valid_from': { lte: '2026-09-12T10:00:10Z' } } },
    { range: { 'offers.commercial_valid_until': { gt: '2026-09-12T10:00:10Z' } } },
    { range: { 'offers.commercial_verified_until': { gt: '2026-09-12T10:00:10Z' } } },
    { range: { 'offers.price_amount': { lte: maxPrice } } }, { term: { 'offers.stock_state': 'in_stock' } },
    { range: { 'offers.stock_verified_until': { gt: '2026-09-12T10:00:10Z' } } }, { term: { 'offers.service_area_ids': 'area-1' } }
  ];
  if (excludedSeller) filter.push({ bool: { must_not: [{ term: { 'offers.seller_id': excludedSeller } }] } });
  return { bool: { filter } };
}
export function productQuery({ tenant='t-b', maxPrice=1300, currency='USD', scale=2, grouped=false, excludedSeller, size=10, from=0 }={}) {
  const O = offerPredicate({ maxPrice, currency, scale, excludedSeller });
  const q = {
    from, size, track_total_hits: true,
    query: { bool: { filter: [
      { term: { tenant_id: tenant } },
      { term: { lifecycle: 'active' } },
      { term: { searchable: true } },
      { nested: { path: 'offers', score_mode: 'none', query: clone(O), inner_hits: {
        name: 'selected_offer', size: 1,
        sort: [{ 'offers.price_amount': 'asc' }, { 'offers.offer_id': 'asc' }]
      } } }
    ] } },
    sort: [
      { 'offers.price_amount': { order: 'asc', mode: 'min', missing: '_last', nested: { path: 'offers', filter: clone(O) } } },
      { item_id: 'asc' }
    ]
  };
  if (grouped) q.collapse = { field: 'group_key' };
  return q;
}
