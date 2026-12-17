import { cp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { resolve } from "node:path";

const root = process.cwd();
const source = resolve(root, "src/arc/static");
const output = resolve(root, "dist");
const apiOrigin = (process.env.ARC_API_ORIGIN || "").replace(/\/$/, "");

if (!apiOrigin || !/^https:\/\//.test(apiOrigin)) {
  throw new Error("Defina ARC_API_ORIGIN como a URL HTTPS pública do backend.");
}

await rm(output, { recursive: true, force: true });
await mkdir(output, { recursive: true });
await mkdir(resolve(output, "static"), { recursive: true });
for (const file of ["app.js", "app.css", "lavadora.js", "icon.svg", "icon-180.png"]) {
  await cp(resolve(source, file), resolve(output, "static", file));
}
for (const file of ["index.html", "entrar.html", "criar-conta.html", "manifest.webmanifest"]) {
  await cp(resolve(source, file), resolve(output, file));
}
const redirects = [
  `/api/* ${apiOrigin}/api/:splat 200`,
  `/saude ${apiOrigin}/saude 200`,
  `/status ${apiOrigin}/status 200`,
  `/ligar ${apiOrigin}/ligar 200`,
  `/desligar ${apiOrigin}/desligar 200`,
  `/ajustar ${apiOrigin}/ajustar 200`,
  `/entrar /entrar.html 200`,
  `/criar-conta /criar-conta.html 200`,
  `/ /index.html 200`,
];
await writeFile(resolve(output, "_redirects"), `${redirects.join("\n")}\n`);

// Confere que o pacote possui as telas usadas pelo app e pelo login.
await Promise.all(["index.html", "entrar.html", "criar-conta.html", "static/app.js", "static/app.css", "static/icon.svg"].map((file) =>
  readFile(resolve(output, file))
));
