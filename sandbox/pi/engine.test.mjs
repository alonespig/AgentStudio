import test from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { once } from "node:events";
import { runPi } from "./engine.mjs";

test("Pi uses the isolated Responses relay and records usage", async () => {
  const events = [];
  const s = createServer(async (req, res) => {
    let data = "";
    for await (const block of req) data += block;
    const body = JSON.parse(data);
    assert.equal(body.model, "deepseek-flash");
    assert.equal(req.headers.authorization, "Bearer isolated");
    assert.equal(req.url, "/v1/responses");
    assert.ok(body.tools?.some((t) => t.name === "shell"));
    res.writeHead(200, { "content-type": "text/event-stream" });
    const send = (type, fields) =>
      res.write(
        "event: " +
          type +
          "\ndata: " +
          JSON.stringify({ type, ...fields }) +
          "\n\n",
      );
    const item = {
      type: "message",
      id: "msg1",
      role: "assistant",
      status: "completed",
      content: [{ type: "output_text", text: "ready", annotations: [] }],
    };
    send("response.created", { response: { id: "r1", status: "in_progress" } });
    send("response.output_item.added", {
      output_index: 0,
      item: { ...item, status: "in_progress", content: [] },
    });
    send("response.content_part.added", {
      output_index: 0,
      content_index: 0,
      part: { type: "output_text", text: "", annotations: [] },
    });
    send("response.output_text.delta", {
      output_index: 0,
      content_index: 0,
      delta: "ready",
    });
    send("response.output_item.done", { output_index: 0, item });
    send("response.completed", {
      response: {
        id: "r1",
        status: "completed",
        output: [item],
        usage: {
          input_tokens: 15,
          input_tokens_details: { cached_tokens: 5 },
          output_tokens: 2,
          total_tokens: 17,
        },
      },
    });
    res.end();
  });
  s.listen(0, "127.0.0.1");
  await once(s, "listening");
  try {
    const result = await runPi(
      { model: "deepseek-flash", names: [], prompt: "status" },
      "http://127.0.0.1:" + s.address().port + "/v1",
      (e) => events.push(e),
      () => {},
    );
    assert.equal(result, "ready");
    const usage = JSON.parse(events.find((e) => e.kind === "usage").message);
    assert.equal(usage.totalTokens, 17);
    assert.equal(usage.cachedInputTokens, 5);
  } finally {
    s.closeAllConnections();
    s.close();
  }
});
