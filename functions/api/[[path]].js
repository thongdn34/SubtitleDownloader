import subtitleApi from "../../cloudflare/worker.mjs";

export function onRequest({ request }) {
  return subtitleApi.fetch(request);
}
