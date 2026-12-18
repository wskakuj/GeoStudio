// Public-only gateway. Never forward owner credentials or arbitrary URLs.
const origin = "https://geostudio-share.nie-pyszcz.workers.dev";
export async function onRequest({request}) {
  const path = new URL(request.url).pathname;
  const isNote = /^\/api\/public\/[A-Za-z0-9_-]{20,64}\/notes$/.test(path);
  const isThread = /^\/api\/public\/[A-Za-z0-9_-]{20,64}\/notes\/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(path);
  const postNote = (isNote || isThread) && request.method === "POST";
  if (request.method !== "GET" && !postNote) return new Response("Method not allowed", {status:405});
  if (postNote && request.headers.get("Origin") !== new URL(request.url).origin)
    return new Response("Forbidden", {status:403});
  if (!postNote && !isThread && !/^\/(?:s\/[A-Za-z0-9_-]{20,64}|api\/public\/[A-Za-z0-9_-]{20,64}|viewer\.(?:js|css)|s\/viewer\.(?:js|css)|health)$/.test(path))
    return new Response("Not found", {status:404});
  try {
    // Forward only the bounded public note request. Never pass cookies or Authorization.
    const init = postNote ? {method:"POST",body:request.body,duplex:"half",
      headers:{"Content-Type":request.headers.get("Content-Type")||"",
        "Origin":new URL(request.url).origin}} : {};
    if (isThread) {
      const key=request.headers.get("X-GeoStudio-Thread-Key")||"";
      if (!/^[A-Za-z0-9_-]{43}$/.test(key)) return new Response("Not found", {status:404});
      init.headers={...init.headers,"X-GeoStudio-Thread-Key":key};
    }
    if (/^\/api\/public\//.test(path)) {
      const code=request.headers.get("X-GeoStudio-Access-Code")||"";
      if (/^[a-f0-9]{32}$/.test(code))
        init.headers={...init.headers,"X-GeoStudio-Access-Code":code};
    }
    const upstream = await fetch(origin + path, {...init,redirect:"manual"});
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
