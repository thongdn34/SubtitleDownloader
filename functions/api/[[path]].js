import subtitleApi from "../../cloudflare/worker.mjs";

export function onRequest({ request, env }) {
  return subtitleApi.fetch(request, env);
}
