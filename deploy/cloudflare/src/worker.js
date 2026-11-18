/**
 * Egg System — Cloudflare Worker public backend front door.
 * Serves Flutter web assets and proxies farm API / camera routes to the
 * Cloudflare Tunnel origin (FARM_ORIGIN). Clients never talk to FastAPI
 * or localhost — only this Worker and/or egg-farm.eggsorting.site.
 *
 * Secrets / vars:
 *   FARM_ORIGIN     e.g. https://egg-farm.eggsorting.site  (no trailing slash)
 *   LIVE_WATCH_URL  optional full /watch URL (defaults to FARM_ORIGIN/watch)
 */
const PROXY_PREFIXES = [
  '/api/',
  '/auth/',
  '/farm/',
  '/downloads',
  '/metrics',
  '/records',
  '/health',
  '/debug',
  '/reset',
  '/weight',
  '/frame',
  '/status',
  '/gate-cue',
  '/stream',
  '/live.jpg',
  '/live.jpgg',
  '/live.mjpeg',
  '/live-status',
  '/watch',
  '/live',
  '/camera',
  '/ping',
  '/evidence',
  '/latest-evidence.jpg',
  '/snapshot.jpg',
];

function shouldProxy(pathname) {
  return PROXY_PREFIXES.some((p) => {
    if (p.endsWith('/')) {
      return pathname === p.slice(0, -1) || pathname.startsWith(p);
    }
    return pathname === p || pathname.startsWith(p + '/');
  });
}

/** /farm/health → /health so hosted UI can use same-origin /farm/* if desired. */
function upstreamPath(pathname) {
  if (pathname === '/farm' || pathname === '/farm/') {
    return '/health';
  }
  if (pathname.startsWith('/farm/')) {
    const rest = pathname.slice('/farm'.length);
    return rest.startsWith('/') ? rest : '/' + rest;
  }
  return pathname;
}

function noStoreHeaders(upstream) {
  const headers = new Headers(upstream.headers);
  headers.set('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0');
  headers.set('Pragma', 'no-cache');
  headers.set('CDN-Cache-Control', 'no-store');
  headers.set('Access-Control-Allow-Origin', '*');
  return headers;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    // Prefer env binding (wrangler.toml [vars] / secret). No hard-pinned dead URLs.
    const farm = (env.FARM_ORIGIN || '').trim().replace(/\/$/, '');

    // Debug: confirm which origin this Worker version is bound to.
    if (url.pathname === '/__farm_origin' || url.pathname === '/api/__farm_origin') {
      return new Response(
        JSON.stringify({
          farmOrigin: farm || null,
          envFarmOrigin: (env.FARM_ORIGIN || '').trim() || null,
          liveWatchUrl: (env.LIVE_WATCH_URL || '').trim() || null,
        }),
        {
          headers: {
            'content-type': 'application/json; charset=utf-8',
            'Cache-Control': 'no-store',
            'Access-Control-Allow-Origin': '*',
          },
        },
      );
    }

    if (request.method === 'OPTIONS' && farm && shouldProxy(url.pathname)) {
      return new Response(null, {
        status: 204,
        headers: {
          'Access-Control-Allow-Origin': '*',
          'Access-Control-Allow-Methods': 'GET,POST,OPTIONS,PUT,PATCH,DELETE',
          'Access-Control-Allow-Headers': '*',
          'Access-Control-Max-Age': '86400',
        },
      });
    }

    if (url.pathname === '/live' || url.pathname === '/camera') {
      const live = (env.LIVE_WATCH_URL || (farm ? `${farm}/watch` : '')).trim();
      if (live) {
        return Response.redirect(live, 302);
      }
    }

    if (farm && shouldProxy(url.pathname)) {
      const path = upstreamPath(url.pathname);
      const target = new URL(farm + path + url.search);
      const headers = new Headers(request.headers);
      headers.delete('host');
      const init = {
        method: request.method,
        headers,
        redirect: 'follow',
      };
      if (request.method !== 'GET' && request.method !== 'HEAD') {
        init.body = request.body;
        init.duplex = 'half';
      }
      try {
        const upstream = await fetch(target, init);
        if (
          path === '/metrics' ||
          path === '/records' ||
          path.startsWith('/records/') ||
          path === '/health' ||
          path === '/live-status' ||
          path === '/status' ||
          path === '/api/status' ||
          path === '/api/gate-cue' ||
          path === '/gate-cue' ||
          path === '/weight' ||
          path === '/reset' ||
          path === '/ping' ||
          path === '/api/ping' ||
          path.startsWith('/auth/') ||
          path === '/downloads' ||
          path.startsWith('/downloads/')
        ) {
          return new Response(upstream.body, {
            status: upstream.status,
            statusText: upstream.statusText,
            headers: noStoreHeaders(upstream),
          });
        }
        const out = new Headers(upstream.headers);
        out.set('Access-Control-Allow-Origin', '*');
        return new Response(upstream.body, {
          status: upstream.status,
          statusText: upstream.statusText,
          headers: out,
        });
      } catch (err) {
        return new Response(
          JSON.stringify({
            ok: false,
            error: 'farm_unreachable',
            detail: String(err && err.message ? err.message : err),
            hint: 'Start farm PC origin + cloudflared tunnel',
          }),
          {
            status: 502,
            headers: {
              'content-type': 'application/json; charset=utf-8',
              'Cache-Control': 'no-store',
              'Access-Control-Allow-Origin': '*',
            },
          },
        );
      }
    }

    if (env.ASSETS) {
      const assetRes = await env.ASSETS.fetch(request);
      const ct = (assetRes.headers.get('content-type') || '').toLowerCase();
      const path = url.pathname || '/';
      const bustCache =
        path === '/' ||
        path.endsWith('.html') ||
        path.endsWith('.js') ||
        path.endsWith('.json') ||
        ct.includes('text/html') ||
        ct.includes('javascript') ||
        ct.includes('json');
      if (!bustCache) {
        return assetRes;
      }
      const headers = new Headers(assetRes.headers);
      headers.set('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0');
      headers.set('Pragma', 'no-cache');
      headers.set('CDN-Cache-Control', 'no-store');
      return new Response(assetRes.body, {
        status: assetRes.status,
        statusText: assetRes.statusText,
        headers,
      });
    }

    return new Response(
      '<!doctype html><html><body style="font-family:sans-serif;padding:2rem">' +
        '<h1>Egg System</h1>' +
        '<p>Static assets missing. Deploy with <code>npx wrangler deploy</code> from deploy/cloudflare.</p>' +
        '<p>Public API: set Worker secret <code>FARM_ORIGIN</code> to the tunnel URL.</p>' +
        '</body></html>',
      { headers: { 'content-type': 'text/html; charset=utf-8' } },
    );
  },
};
