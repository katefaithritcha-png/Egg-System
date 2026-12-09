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
];

/** Flutter SPA pages — must NOT be proxied to the farm API (prefix /auth/ would steal them). */
const AUTH_SPA_PATHS = new Set([
  '/auth',
  '/auth/forgot',
  '/auth/verify',
  '/auth/reset',
]);

function normalizePath(pathname) {
  if (pathname.length > 1 && pathname.endsWith('/')) {
    return pathname.slice(0, -1);
  }
  return pathname || '/';
}

function shouldProxy(pathname) {
  const bare = normalizePath(pathname);
  // Keep hosted UI routes on Assets; only real /auth/* API calls go upstream.
  if (AUTH_SPA_PATHS.has(bare)) {
    return false;
  }
  return PROXY_PREFIXES.some((p) => {
    if (p.endsWith('/')) {
      return pathname === p.slice(0, -1) || pathname.startsWith(p);
    }
    return pathname === p || pathname.startsWith(p + '/');
  });
}

/**
 * Only rewrite known /farm aliases.
 * Do NOT strip /farm from /farm/snapshot — that API lives at /farm/snapshot on the farm.
 * (Old rewrite turned it into /snapshot and broke inventory sync.)
 */
function upstreamPath(pathname) {
  if (pathname === '/farm' || pathname === '/farm/' || pathname === '/farm/health') {
    return '/health';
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
          path === '/farm/snapshot' ||
          path.startsWith('/farm/') ||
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
      const path = url.pathname || '/';
      const headers = new Headers(assetRes.headers);

      // Heavy engine files rarely change — cache so return visits are fast.
      // App shell JS/HTML still no-store so deploys show up immediately.
      const longLived =
        path.startsWith('/canvaskit/') ||
        path.startsWith('/assets/') ||
        path.startsWith('/icons/') ||
        path.endsWith('.wasm') ||
        path.endsWith('.otf') ||
        path.endsWith('.ttf') ||
        path.endsWith('.png') ||
        path.endsWith('.jpg') ||
        path.endsWith('.jpeg') ||
        path.endsWith('.webp') ||
        path.endsWith('.frag');
      const appShell =
        path === '/' ||
        path.endsWith('.html') ||
        path.endsWith('flutter_bootstrap.js') ||
        path.endsWith('flutter_service_worker.js') ||
        path.endsWith('main.dart.js') ||
        path.endsWith('flutter.js') ||
        path.endsWith('version.json') ||
        path.endsWith('manifest.json');
      const revalidatedBundle = false;

      if (longLived) {
        headers.set('Cache-Control', 'public, max-age=2592000, immutable');
        headers.set('CDN-Cache-Control', 'public, max-age=2592000');
        headers.delete('Pragma');
      } else if (revalidatedBundle) {
        // Cache multi-MB Flutter JS with ETag revalidation so repeat visits open
        // instantly instead of re-downloading the entire bundle every refresh.
        headers.set('Cache-Control', 'public, max-age=3600, must-revalidate');
        headers.set('CDN-Cache-Control', 'public, max-age=3600');
        headers.delete('Pragma');
      } else if (appShell) {
        headers.set('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0');
        headers.set('Pragma', 'no-cache');
        headers.set('CDN-Cache-Control', 'no-store');
      } else {
        headers.set('Cache-Control', 'public, max-age=86400');
        headers.set('CDN-Cache-Control', 'public, max-age=86400');
      }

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
