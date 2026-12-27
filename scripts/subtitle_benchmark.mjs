// Replay the shared match benchmark through the Pages Function with no provider calls.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

export const cases = JSON.parse(readFileSync(
  new URL("../tests/fixtures/subtitle-matching-benchmark.json", import.meta.url), "utf8",
));

export async function replayHosted(worker, example) {
  const upstream = globalThis.fetch;
  const requests = [];
  try {
    globalThis.fetch = async (url) => {
      const params = Object.fromEntries(url.searchParams);
      requests.push(params);
      const titleQuery = example.requests.at(-1) ?? {};
      const accepted = Object.keys(params).length === Object.keys(titleQuery).length &&
        Object.entries(titleQuery).every(([key, value]) => params[key] === String(value));
      const rows = params.moviehash ? example.hashRows : accepted ? example.titleRows : [];
      return Response.json({ data: (rows ?? []).map(attributes => ({ attributes })), total_pages: 1 });
    };
    const origin = "https://subframe.example";
    const response = await worker.fetch(new Request(origin + "/api/search", {
      method: "POST",
      headers: { Origin: origin, "Content-Type": "application/json", "X-Subframe": "1" },
      body: JSON.stringify({ key: "benchmark-key", ...example.input }),
    }), { SUBTITLE_LIMITER: { fetch: async () => new Response(null, { status: 204 }) } });
    const result = await response.json();
    const files = result.files ?? [];
    return {
      status: response.status, requests, order: files.map(file => file.id),
      reasons: Object.fromEntries(files.map(file => [file.id, file.matchReasons ?? []])),
      needsTitle: result.needsTitle ?? false,
    };
  } finally {
    globalThis.fetch = upstream;
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const { default: worker } = await import(pathToFileURL(resolve(process.argv[2], "cloudflare/worker.mjs")));
  console.info = () => {};
  const results = [];
  for (const example of cases) results.push(await replayHosted(worker, example));
  process.stdout.write(JSON.stringify(results));
}
