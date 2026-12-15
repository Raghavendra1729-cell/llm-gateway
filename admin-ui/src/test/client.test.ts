import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, NetworkError, request } from "../api/client";
import { json } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

describe("request", () => {
  it("sends the admin key header", async () => {
    const fetchMock = vi.fn().mockResolvedValue(json([]));
    vi.stubGlobal("fetch", fetchMock);
    await request("/admin/keys", { adminKey: "secret" });
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/admin/keys");
    expect(init.headers["X-Admin-Key"]).toBe("secret");
  });

  it("turns an OpenAI-shaped error into an ApiError", async () => {
    const body = { error: { message: "key not found", type: "invalid_request", code: "invalid_request" } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(body, 404)));
    const error = await request("/admin/keys/x", { adminKey: "k" }).catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 404, code: "invalid_request", message: "key not found" });
  });

  it("reports a network failure as a different error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("failed to fetch")));
    const error = await request("/admin/keys", { adminKey: "k" }).catch((e) => e);
    expect(error).toBeInstanceOf(NetworkError);
    expect(error).not.toBeInstanceOf(ApiError);
  });

  it("drops empty query values", async () => {
    const fetchMock = vi.fn().mockResolvedValue(json({}));
    vi.stubGlobal("fetch", fetchMock);
    await request("/admin/requests", { adminKey: "k", query: { provider: "hf", status: "", failovers_gt0: false, limit: 50 } });
    expect(fetchMock.mock.calls[0]![0]).toBe("/admin/requests?provider=hf&limit=50");
  });

  it("falls back to the status text when the body has no error object", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 502, statusText: "Bad Gateway" })));
    const error = await request("/admin/keys", { adminKey: "k" }).catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ message: "Bad Gateway", code: "unknown", status: 502 });
  });

  it("passes the abort signal to fetch and does not call an abort a network error", async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn().mockImplementation(async (_url: string, init: RequestInit) => {
      controller.abort();
      throw init.signal!.reason;
    });
    vi.stubGlobal("fetch", fetchMock);
    const error = await request("/admin/keys", { adminKey: "k", signal: controller.signal }).catch((e) => e);
    expect(fetchMock.mock.calls[0]![1].signal).toBe(controller.signal);
    expect(error).not.toBeInstanceOf(NetworkError);
  });
});
