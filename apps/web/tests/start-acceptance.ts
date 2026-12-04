import { spawn } from "node:child_process";

export default async function startAcceptance() {
  if (process.env.CHA_TEST_REUSE_SERVER === "1") return;
  const server = spawn(process.execPath, ["scripts/serve-acceptance.mjs"], { stdio: ["ignore", "inherit", "inherit", "ipc"], windowsHide: true });
  const exited = new Promise<void>((resolve) => {
    server.once("exit", () => resolve());
    server.once("error", () => resolve());
  });

  async function stop() {
    if (server.connected) server.send("shutdown");
    const timeout = setTimeout(() => server.kill(), 4000);
    await exited;
    clearTimeout(timeout);
  }

  try {
    await new Promise<void>((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error("Acceptance ingress did not become ready.")), 60_000);
      server.on("message", (message) => {
        if (message === "ready") { clearTimeout(timeout); resolve(); }
      });
      server.once("exit", (code) => { clearTimeout(timeout); reject(new Error(`Acceptance server exited (${code}).`)); });
      server.once("error", (error) => { clearTimeout(timeout); reject(error); });
    });
  } catch (error) {
    await stop();
    throw error;
  }
  return stop;
}
