// A stand-in for OpenRouter's Decisions endpoint, for the e2e tests, so none of them
// calls the judge. It gives a C, and fails when the explanation asks it to. The port is
// its argument.
import { createServer } from "node:http";

createServer((request, response) => {
  let body = "";
  request.on("data", (chunk: Buffer) => {
    body += chunk.toString();
  });
  request.on("end", () => {
    response.setHeader("Content-Type", "application/json");
    if (body.includes("The judge fails.")) {
      response.statusCode = 503;
      response.end("{}");
      return;
    }
    response.end(
      JSON.stringify({
        model: "typesafe/jev-1.13",
        usage: { input_tokens: 400, output_tokens: 3, cost: 0.0001 },
        answers: {
          grade: {
            type: "score",
            score: 1.85,
            probabilities: { "0": 0, "1": 0.4, "2": 0.35, "3": 0.25 },
          },
          same_grounds: { type: "noul", noul: 0.9 },
          same_section: { type: "noul", noul: 0.2 },
        },
      }),
    );
  });
}).listen(Number(process.argv[2]), "127.0.0.1");
