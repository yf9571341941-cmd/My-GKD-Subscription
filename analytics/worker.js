const ALLOWED = new Set(["/gkd.json5", "/gkd.version.json5"]);

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "OPTIONS") return new Response(null, { headers: cors() });

    if (url.pathname === "/") return new Response(DASHBOARD, {
      headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" }
    });

    if (url.pathname === "/api/stats") {
      if (!authorized(request, env)) return json({ error: "Unauthorized" }, 401);
      return json(await stats(env));
    }

    if (!ALLOWED.has(url.pathname) || request.method !== "GET" && request.method !== "HEAD") {
      return new Response("Not found", { status: 404 });
    }

    const endpoint = url.pathname === "/gkd.json5" ? "subscription" : "version";
    const upstream = await fetch(env.UPSTREAM_BASE + url.pathname, {
      headers: { "user-agent": "My-GKD-Subscription-Analytics/1.0" },
      cf: { cacheTtl: 60, cacheEverything: true }
    });
    if (!upstream.ok) return new Response("Subscription source temporarily unavailable", { status: 502 });

    // Hash IP + user-agent with a server-side secret; never store raw IP addresses.
    if (request.method === "GET" && env.DB && env.ANALYTICS_SALT) {
      const ip = request.headers.get("CF-Connecting-IP") || "unknown";
      const ua = request.headers.get("User-Agent") || "unknown";
      const day = new Date().toISOString().slice(0, 10);
      const bytes = new TextEncoder().encode(ip + "|" + ua + "|" + env.ANALYTICS_SALT);
      const digest = await crypto.subtle.digest("SHA-256", bytes);
      const visitor = [...new Uint8Array(digest)].map(x => x.toString(16).padStart(2, "0")).join("");
      await env.DB.prepare(
        "INSERT OR IGNORE INTO request_events(day, endpoint, visitor_hash) VALUES (?, ?, ?)"
      ).bind(day, endpoint, visitor).run();
    }

    const headers = new Headers(upstream.headers);
    headers.set("access-control-allow-origin", "*");
    headers.set("cache-control", "public, max-age=60");
    let body = null;
    if (request.method !== "HEAD") {
      body = await upstream.text();
      if (endpoint === "subscription") {
        // Route GKD update checks through this Worker without changing ID or version.
        body = body.replace(
          "https://raw.githubusercontent.com/yf9571341941-cmd/My-GKD-Subscription/main/dist/gkd.version.json5",
          url.origin + "/gkd.version.json5"
        );
        headers.delete("content-length");
        headers.delete("etag");
      }
    }
    return new Response(body, { status: upstream.status, headers });
  }
};

function authorized(request, env) {
  const token = request.headers.get("authorization") || "";
  return !!env.ADMIN_TOKEN && token === "Bearer " + env.ADMIN_TOKEN;
}
function cors() {
  return { "access-control-allow-origin": "*", "access-control-allow-methods": "GET,HEAD,OPTIONS",
    "access-control-allow-headers": "authorization,content-type" };
}
function json(value, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { "content-type": "application/json; charset=utf-8", ...cors(), "cache-control": "no-store" } });
}
async function stats(env) {
  const totals = await env.DB.prepare(
    "SELECT endpoint, COUNT(*) AS unique_days_visitors FROM request_events GROUP BY endpoint"
  ).all();
  const daily = await env.DB.prepare(
    "SELECT day, endpoint, COUNT(*) AS unique_visitors FROM request_events WHERE day >= date('now','-29 days') GROUP BY day, endpoint ORDER BY day"
  ).all();
  const summary = await env.DB.prepare(
    "SELECT COUNT(DISTINCT CASE WHEN day = date('now') AND endpoint='subscription' THEN visitor_hash END) AS today, COUNT(DISTINCT CASE WHEN day >= date('now','-6 days') AND endpoint='subscription' THEN visitor_hash || day END) AS requests_7d, COUNT(DISTINCT CASE WHEN day >= date('now','-29 days') AND endpoint='subscription' THEN visitor_hash END) AS active_30d, SUM(CASE WHEN endpoint='subscription' THEN 1 ELSE 0 END) AS subscription_total, SUM(CASE WHEN endpoint='version' THEN 1 ELSE 0 END) AS version_total FROM request_events"
  ).first();
  return { summary, totals: totals.results || [], daily: daily.results || [], note: "Unique visitor estimates use a daily hash of IP and user-agent; they are not verified device or subscriber counts." };
}

const DASHBOARD = `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>GKD 订阅统计</title><style>body{font:16px system-ui;max-width:900px;margin:32px auto;padding:0 16px;color:#182230}button,input{font:inherit;padding:10px;border:1px solid #bbb;border-radius:8px}button{cursor:pointer}#cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:20px 0}.card{padding:16px;border:1px solid #ddd;border-radius:12px}.n{font-size:26px;font-weight:700}pre{white-space:pre-wrap;background:#f5f6f8;padding:12px;border-radius:8px}</style><h2>GKD 订阅使用统计</h2><p>输入管理员令牌查看统计。令牌只在本次页面请求中使用。</p><input id="token" type="password" placeholder="ADMIN_TOKEN"><button id="load">加载统计</button><div id="cards"></div><pre id="detail">等待授权…</pre><script>document.querySelector('#load').onclick=async()=>{const t=document.querySelector('#token').value;const r=await fetch('/api/stats',{headers:{authorization:'Bearer '+t}});const d=await r.json();if(!r.ok){document.querySelector('#detail').textContent='授权失败';return}const s=d.summary||{};document.querySelector('#cards').innerHTML=[['今日独立来源',s.today],['近7天请求日去重',s.requests_7d],['近30天独立来源',s.active_30d],['订阅请求总量',s.subscription_total],['版本检查请求',s.version_total]].map(x=>'<div class="card">'+x[0]+'<div class="n">'+(x[1]??0)+'</div></div>').join('');document.querySelector('#detail').textContent=JSON.stringify({daily:d.daily,note:d.note},null,2)};</script></html>`;
