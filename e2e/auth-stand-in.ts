// A stand-in for Supabase Auth, for the e2e tests: it signs in whoever knows the
// tests' password, signs tokens with a key of its own and serves the public half.
// Its arguments are the port and the password.
import { generateKeyPairSync, randomUUID, sign } from "node:crypto";
import type { IncomingMessage } from "node:http";
import { createServer } from "node:http";

const [port, knownPassword] = process.argv.slice(2);
const HOUR = 3600;
const { privateKey, publicKey } = generateKeyPairSync("ec", {
  namedCurve: "P-256",
});
const kid = randomUUID();
const jwk = { ...publicKey.export({ format: "jwk" }), kid, alg: "ES256" };

function encode(part: object): string {
  return Buffer.from(JSON.stringify(part)).toString("base64url");
}

function token(email: string, expires: number): string {
  const body = `${encode({ alg: "ES256", typ: "JWT", kid })}.${encode({ email, aud: "authenticated", exp: expires })}`;
  const signature = sign("sha256", Buffer.from(body), {
    key: privateKey,
    dsaEncoding: "ieee-p1363",
  });
  return `${body}.${signature.toString("base64url")}`;
}

function signIn(email: string, password: string): [number, object] {
  if (password !== knownPassword) {
    return [400, { error_code: "invalid_credentials", msg: "Invalid login" }];
  }
  const expires = Math.floor(Date.now() / 1000) + HOUR;
  const session = {
    access_token: token(email, expires),
    token_type: "bearer",
    expires_in: HOUR,
    expires_at: expires,
    refresh_token: randomUUID(),
    user: { id: email, aud: "authenticated", email },
  };
  return [200, session];
}

async function bodyOf(request: IncomingMessage): Promise<string> {
  let body = "";
  for await (const chunk of request) body += String(chunk);
  return body;
}

async function reply(request: IncomingMessage): Promise<[number, object]> {
  const path = (request.url ?? "").split("?")[0];
  if (path === "/auth/v1/.well-known/jwks.json") return [200, { keys: [jwk] }];
  if (path === "/auth/v1/token") {
    const { email, password } = JSON.parse(await bodyOf(request)) as {
      email: string;
      password: string;
    };
    return signIn(email, password);
  }
  return [200, {}];
}

createServer((request, response) => {
  // The dashboard is on another origin, so the browser checks before each request.
  response.setHeader("Access-Control-Allow-Origin", "*");
  response.setHeader("Access-Control-Allow-Headers", "*, authorization");
  response.setHeader("Access-Control-Allow-Methods", "GET, POST");
  if (request.method === "OPTIONS") {
    response.end();
    return;
  }
  void reply(request).then(([status, body]) => {
    response.statusCode = status;
    response.setHeader("Content-Type", "application/json");
    response.end(JSON.stringify(body));
  });
}).listen(Number(port), "127.0.0.1");
