// Fails if the first page needs more JavaScript than the console design allows, or if the build
// contains something that the content policy would block.
import { readdirSync, readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";

const LIMIT = 250 * 1024;
const html = readFileSync("dist/index.html", "utf8");
const first = [...html.matchAll(/(?:src|href)="(\/[^"]+\.js)"/g)].map((found) => found[1]);
const size = first.reduce((sum, file) => sum + gzipSync(readFileSync(`dist${file}`)).length, 0);
console.log(`first page: ${Math.round(size / 1024)} KB of compressed JavaScript in ${first.length} files`);

const problems = [];
if (first.length < 2) problems.push("theme.js or the program is missing in index.html");
if (size > LIMIT) problems.push(`more than ${LIMIT / 1024} KB`);
if (/<script(?![^>]*\ssrc=)|<style|\sstyle=/.test(html)) problems.push("inline code in index.html");
for (const file of readdirSync("dist/assets"))
  if (file.endsWith(".css") && /url\((?!["']?\/assets\/)/.test(readFileSync(`dist/assets/${file}`, "utf8")))
    problems.push(`${file} loads something from elsewhere`);
if (problems.length) {
  console.error(problems.join("\n"));
  process.exit(1);
}
