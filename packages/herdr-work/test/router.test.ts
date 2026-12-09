import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { type SplicedockClient, UseJevRouter } from "../src/splicedock.js";

function router(reply: unknown): UseJevRouter {
  const sd = { call: async () => reply } as unknown as SplicedockClient;
  return new UseJevRouter(sd);
}

describe("UseJevRouter", () => {
  it("keeps model, effort and variant from use-jev", async () => {
    const r = await router({
      role: "implement",
      effort: "high",
      target: { provider: "opencode", template: "opencode", model: "opencode-go/deepseek-v4.1-flash", variant: "high" },
      fallback: { provider: "codex", template: "codex", model: "gpt-6.1-terra", effort: "medium" },
      escalate: { provider: "codex", model: "gpt-6.1-sol", effort: "high" },
    }).route({ task: "t", currentHost: "h" });
    assert.deepEqual(r.target, {
      provider: "opencode",
      template: "opencode",
      model: "opencode-go/deepseek-v4.1-flash",
      variant: "high",
    });
    assert.deepEqual(r.fallback, { provider: "codex", template: "codex", model: "gpt-6.1-terra", effort: "medium" });
    assert.deepEqual(r.escalate, { provider: "codex", template: "codex", model: "gpt-6.1-sol", effort: "high" });
  });

  it("uses the top-level effort for a target without effort or variant", async () => {
    const r = await router({
      effort: "xhigh",
      target: { provider: "claude", template: "claude", model: "claude-opus-5-5" },
    }).route({ task: "t", currentHost: "h" });
    assert.equal(r.target.effort, "xhigh");
  });

  it("gives the default target the top-level effort when use-jev names no target", async () => {
    const r = await router({ role: "answer", effort: "low", target: null }).route({ task: "t", currentHost: "h" });
    assert.deepEqual(r.target, { provider: "codex", template: "codex", effort: "low" });
  });
});
