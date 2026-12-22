// Netlify build step: proxy /api/* to the backend so the SPA and API share one origin.
// The session cookie then stays first-party and the backend's CSRF Origin check passes unchanged.
import { writeFileSync } from "node:fs";

const raw = process.env.BACKEND_URL;
if (!raw) {
  console.error("BACKEND_URL is not set. Add it in Netlify → Site configuration → Environment variables.");
  process.exit(1);
}
let backend;
try {
  backend = new URL(raw);
} catch {
  console.error(`BACKEND_URL is not a valid URL: ${raw}`);
  process.exit(1);
}
if (backend.protocol !== "https:") {
  console.error(`BACKEND_URL must use https: ${raw}`);
  process.exit(1);
}
const origin = backend.origin; // drops any path or trailing slash
writeFileSync("dist/_redirects", `/api/*  ${origin}/api/:splat  200!\n`);
console.log(`Wrote dist/_redirects: /api/* -> ${origin}/api/:splat`);
