import { createContext, useContext } from "react";
import type { Handler } from "./api";

export const SignedInHandler = createContext<Handler | null>(null);

/** The handler who is signed in. Every page is inside a sign-in. */
export function useHandler(): Handler {
  const handler = useContext(SignedInHandler);
  if (!handler) throw new Error("No handler is signed in");
  return handler;
}
