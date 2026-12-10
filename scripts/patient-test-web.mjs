import { existsSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [stopFile, port] = process.argv.slice(2);
const vite = pathToFileURL(resolve("node_modules/vite/dist/node/index.js"));
const { createServer } = await import(vite.href);
const server = await createServer({
  mode: "patient-test",
  server: { host: "127.0.0.1", port: Number(port), strictPort: true },
});

try {
  if (!existsSync(stopFile)) {
    await server.listen();
    await new Promise((done) => {
      const timer = setInterval(() => {
        if (existsSync(stopFile)) {
          clearInterval(timer);
          done();
        }
      }, 200);
    });
  }
} finally {
  await server.close();
  console.log("Isolated Vite server shut down.");
}
