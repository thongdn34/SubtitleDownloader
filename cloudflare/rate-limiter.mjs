const bindings = new Map([
  ["/api/login", "LOGIN"],
  ["/api/search", "SEARCH"],
  ["/api/download", "DOWNLOAD"],
]);

export default {
  async fetch(request, env) {
    const binding = bindings.get(new URL(request.url).pathname);
    if (!binding || request.method !== "POST") return new Response(null, { status: 404 });

    const key = await request.text();
    const { success } = await env[binding].limit({ key });
    return new Response(null, { status: success ? 204 : 429 });
  },
};
