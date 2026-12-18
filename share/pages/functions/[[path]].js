// Public-only gateway. Never forward owner credentials or arbitrary URLs.
const origin = "https://geostudio-share.nie-pyszcz.workers.dev";
export async function onRequest({request}) {
  const path = new URL(request.url).pathname;
  if (request.method !== "GET") return new Response("Method not allowed", {status:405});
  if (!/^\/(?:s\/[A-Za-z0-9_-]{20,64}|api\/public\/[A-Za-z0-9_-]{20,64}|viewer\.(?:js|css)|s\/viewer\.(?:js|css)|health)$/.test(path))
    return new Response("Not found", {status:404});
  try {
    const upstream = await fetch(origin + path, {redirect:"manual"});
    if (upstream.status >= 300 && upstream.status < 400) return new Response("Unavailable", {status:502});
    const headers = new Headers(upstream.headers);
    headers.delete("set-cookie");
    headers.set("Cache-Control","no-store");
    headers.set("Referrer-Policy","no-referrer");
    return new Response(upstream.body,{status:upstream.status,headers});
  } catch {
    return new Response("Unavailable",{status:502});
  }
}
