// A stand-in for the agent's service, for the e2e tests: it records each request
// the backend sends it, with its body, and lists them at GET /received. The tests
// never reach the agent's service that `npm run dev` starts. The port is its argument.
import { createServer } from "node:http";

const received: string[] = [];

createServer((request, response) => {
  const asked = `${request.method ?? ""} ${request.url ?? ""}`;
  response.setHeader("Content-Type", "application/json");
  if (asked === "GET /received") {
    response.end(JSON.stringify(received));
    return;
  }
  if (asked === "GET /health") {
    response.end(JSON.stringify({ status: "ok" }));
    return;
  }
  let body = "";
  request.on("data", (chunk: Buffer) => {
    body += chunk.toString();
  });
  request.on("end", () => {
    received.push(`${asked} ${body}`.trim());
    response.statusCode = 202;
    response.end("{}");
  });
}).listen(Number(process.argv[2]), "127.0.0.1");
