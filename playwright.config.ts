import { defineConfig } from "@playwright/test";
import { rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { AGENT, AGENT_PORT, API_KEY } from "./e2e/agent";
import { AUTH, AUTH_PORT, PASSWORD } from "./e2e/auth";
import { COPILOT, COPILOT_PORT } from "./e2e/copilot";

const BACKEND = "http://127.0.0.1:8001";
// Where the stand-in for the judge listens.
const JUDGE_PORT = 8005;
const JUDGE = `http://127.0.0.1:${String(JUDGE_PORT)}`;

// The tests run against their own backend and dashboard, on their own ports,
// so a running `npm run dev` and its database are never touched.
const database = join(tmpdir(), "undercover-e2e.db");

// Workers load this file too; only the main process, before the servers
// start, clears the database so every run starts from the seed data.
if (process.env.TEST_WORKER_INDEX === undefined) {
  rmSync(database, { force: true });
}

export default defineConfig({
  testDir: "e2e",
  // The tests share one database, and the app allows one piece of the agent's work at a
  // time, so the files take turns.
  workers: 1,
  outputDir: "e2e/test-results",
  reporter: "list",
  use: { baseURL: "http://localhost:5174" },
  webServer: [
    // A stand-in for the agent, so a sign-off never reaches the real one.
    {
      command: `node e2e/agent-stand-in.ts ${String(AGENT_PORT)} ${API_KEY}`,
      url: `${AGENT}/ping`,
      reuseExistingServer: false,
    },
    {
      command: `node e2e/auth-stand-in.ts ${String(AUTH_PORT)} ${PASSWORD}`,
      url: `${AUTH}/health`,
      reuseExistingServer: false,
    },
    {
      command: `node e2e/judge-stand-in.ts ${String(JUDGE_PORT)}`,
      url: JUDGE,
      reuseExistingServer: false,
    },
    {
      command: `node e2e/copilot-stand-in.ts ${String(COPILOT_PORT)} ${BACKEND}`,
      url: `${COPILOT}/ping`,
      reuseExistingServer: false,
    },
    {
      command: "uv run -m uvicorn backend.main:app --port 8001",
      url: `${BACKEND}/api/health`,
      reuseExistingServer: false,
      env: {
        UNDERCOVER_DB: database,
        UNDERCOVER_AGENT: AGENT,
        UNDERCOVER_AGENT_RUNTIME: "",
        UNDERCOVER_COPILOT: COPILOT,
        UNDERCOVER_COPILOT_RUNTIME: "",
        UNDERCOVER_API_KEY: API_KEY,
        VITE_SUPABASE_URL: AUTH,
        OPENROUTER_ORIGIN: JUDGE,
        OPENROUTER_API_KEY: "a-key",
      },
    },
    {
      command: "npx vite dashboard --port 5174 --strictPort",
      url: "http://localhost:5174",
      reuseExistingServer: false,
      env: {
        UNDERCOVER_API: BACKEND,
        VITE_SUPABASE_URL: AUTH,
        VITE_SUPABASE_PUBLISHABLE_KEY: "a-publishable-key",
      },
    },
  ],
});
