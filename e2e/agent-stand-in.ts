// A stand-in for the agent, for the e2e tests: it accepts each payload the backend posts
// to /invocations with the agent's key, and lists them at GET /received. The tests never
// reach the agent that `npm run dev` starts. The port and the key are its arguments.
import { createServer } from "node:http";

const [port, key] = process.argv.slice(2);
const received: unknown[] = [];

createServer((request, response) => {
  const asked = `${request.method ?? ""} ${request.url ?? ""}`;
  const reply = (status: number, answer: unknown) => {
    response.writeHead(status, { "Content-Type": "application/json" });
    response.end(JSON.stringify(answer));
  };
  if (asked === "GET /received") {
    reply(200, received);
  } else if (asked === "GET /ping") {
    reply(200, { status: "Healthy" });
  } else if (asked !== "POST /invocations") {
    reply(404, { error: "Not found" });
  } else if (request.headers.authorization !== `Bearer ${key}`) {
    reply(401, { error: "This needs the agent's key" });
  } else {
    let body = "";
    request.on("data", (chunk: Buffer) => {
      body += chunk.toString();
    });
    request.on("end", () => {
      received.push(JSON.parse(body));
      reply(200, { accepted: true });
    });
  }
}).listen(Number(port), "127.0.0.1");
