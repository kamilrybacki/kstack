import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { buildAgentArgv, describeTarget } from "../src/launch.js";

/** The agent command line that follows the `sh -c <env> agent` prefix. */
function agentPart(argv: string[] | null): string[] {
  assert.ok(argv, "expected an argv");
  assert.equal(argv[0], "sh");
  assert.equal(argv[1], "-c");
  assert.match(argv[2]!, /SPLICEDOCK_MCP_TOKEN/);
  assert.match(argv[2]!, /exec "\$@"$/);
  assert.equal(argv[3], "agent");
  return argv.slice(4);
}

describe("buildAgentArgv", () => {
  it("returns null without model or effort so the plain template is used", () => {
    assert.equal(buildAgentArgv({ provider: "claude", template: "claude" }, "hi"), null);
  });

  it("returns null for an unknown provider", () => {
    assert.equal(buildAgentArgv({ provider: "gemini", template: "gemini", model: "x" }, "hi"), null);
  });

  it("claude: --model and --effort, prompt last", () => {
    const a = agentPart(
      buildAgentArgv({ provider: "claude", template: "claude", model: "claude-sonnet-5-5", effort: "high" }, "do it"),
    );
    assert.match(a[0]!, /\/claude"?$/);
    assert.deepEqual(a.slice(1), [
      "--dangerously-skip-permissions",
      "--model",
      "claude-sonnet-5-5",
      "--effort",
      "high",
      "do it",
    ]);
  });

  it("claude: maps minimal effort to low", () => {
    const a = agentPart(buildAgentArgv({ provider: "claude", template: "claude", effort: "minimal" }, "p"));
    assert.deepEqual(a.slice(-3), ["--effort", "low", "p"]);
  });

  it("codex: -m and model_reasoning_effort, max clamps to xhigh", () => {
    const a = agentPart(
      buildAgentArgv({ provider: "codex", template: "codex", model: "gpt-6.1-terra", effort: "max" }, "p"),
    );
    assert.deepEqual(a.slice(1), [
      "--no-daemon",
      "--dangerously-bypass-approvals-and-sandbox",
      "-m",
      "gpt-6.1-terra",
      "-c",
      'model_reasoning_effort="xhigh"',
      "p",
    ]);
  });

  it("reviewer template uses codex flags", () => {
    const a = agentPart(buildAgentArgv({ provider: "codex", template: "reviewer", model: "m" }, "p"));
    assert.ok(a.includes("-m"));
  });

  it("opencode: one-shot model and variant", () => {
    const a = agentPart(
      buildAgentArgv(
        { provider: "opencode", template: "opencode", model: "opencode-go/deepseek-v4.1-flash", variant: "high" },
        "p",
      ),
    );
    assert.deepEqual(a.slice(1), ["run", "-m", "opencode-go/deepseek-v4.1-flash", "--variant", "high", "--", "p"]);
  });

  it("opencode: finish after the assigned task even with default routing", () => {
    const argv = buildAgentArgv({ provider: "opencode", template: "opencode" }, "--task");
    assert.deepEqual(agentPart(argv).slice(1), ["run", "--", "--task"]);
  });

  it("pi: --model and --thinking", () => {
    const a = agentPart(buildAgentArgv({ provider: "pi", template: "pi", model: "litellm/x", effort: "medium" }, "p"));
    assert.deepEqual(a.slice(1), ["--model", "litellm/x", "--thinking", "medium", "p"]);
  });

  it("pi: variant counts as thinking when effort is missing", () => {
    const a = agentPart(buildAgentArgv({ provider: "pi", template: "pi", variant: "high" }, "p"));
    assert.deepEqual(a.slice(1), ["--thinking", "high", "p"]);
  });
});

describe("describeTarget", () => {
  it("lists only the fields that are set", () => {
    assert.equal(describeTarget({ provider: "codex", template: "codex" }), "provider=codex template=codex");
    assert.equal(
      describeTarget({ provider: "codex", template: "codex", model: "m", effort: "high" }),
      "provider=codex template=codex model=m effort=high",
    );
  });
});
