import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useResource } from "./useResource";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

/** Answers that come only when the test sends them. */
function slowly() {
  const waiting: ((reply: Response) => void)[] = [];
  const fetched = vi.fn(
    () => new Promise<Response>((resolve) => waiting.push(resolve)),
  );
  vi.stubGlobal("fetch", fetched);
  const answer = (body: unknown, status = 200) =>
    act(async () => {
      waiting.shift()?.(Response.json(body, { status }));
      await vi.advanceTimersByTimeAsync(0);
    });
  return { fetched, answer };
}

function wait(ms: number) {
  return act(() => vi.advanceTimersByTimeAsync(ms));
}

it("asks again only once it has an answer or an error", async () => {
  vi.useFakeTimers();
  const { fetched, answer } = slowly();
  const { result } = renderHook(() => useResource<number>("/api/n", 1000));
  await wait(5000);
  expect(fetched).toHaveBeenCalledTimes(1);

  await answer(1);
  expect(result.current.data).toBe(1);
  await wait(999);
  expect(fetched).toHaveBeenCalledTimes(1);
  await wait(1);
  expect(fetched).toHaveBeenCalledTimes(2);

  await answer({ detail: "Busy" }, 500);
  expect(result.current).toMatchObject({ data: 1, error: "Busy" });
  await wait(1000);
  expect(fetched).toHaveBeenCalledTimes(3);
});

it("stops asking once the page has gone", async () => {
  vi.useFakeTimers();
  const { fetched, answer } = slowly();
  const { unmount } = renderHook(() => useResource<number>("/api/n", 1000));
  unmount();
  await answer(1);
  await wait(5000);
  expect(fetched).toHaveBeenCalledTimes(1);
});

it("asks once when it isn't polling", async () => {
  vi.useFakeTimers();
  const { fetched, answer } = slowly();
  renderHook(() => useResource<number>("/api/n", null));
  await answer(1);
  await wait(5000);
  expect(fetched).toHaveBeenCalledTimes(1);
});
