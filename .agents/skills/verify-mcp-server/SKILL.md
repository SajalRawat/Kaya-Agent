---
name: verify-mcp-server
description: Verify a Kaya procurement MCP specialist server by launching it over stdio, calling its tool(s) via an MCP client, and capturing the JSON output and logs/runs.jsonl entry as evidence.
---

# Verify MCP Server

Use this skill whenever you implement or modify a procurement specialist MCP server in `src/kaya_procurement/servers/`.

## Verification Steps

1. **Launch & Call via MCP Client (stdio)**
   Run a one-shot Python verification script using `uv run python -c "..."` that:
   - Starts the target server module (e.g., `kaya_procurement.servers.spec_compliance`) via `mcp.client.stdio.stdio_client`.
   - Initializes `mcp.ClientSession`, calls `await session.list_tools()`, and invokes `await session.call_tool(<tool_name>, arguments={...})`.
   - Prints the raw JSON tool output.

   Example for `spec_compliance`:
   ```bash
   uv run python -c '
   import asyncio, json
   from mcp import ClientSession, StdioServerParameters
   from mcp.client.stdio import stdio_client

   async def main():
       params = StdioServerParameters(
           command="uv",
           args=["run", "python", "-m", "kaya_procurement.servers.spec_compliance"],
       )
       async with stdio_client(params) as (read, write):
           async with ClientSession(read, write) as session:
               await session.initialize()
               tools = await session.list_tools()
               print("TOOLS:", [t.name for t in tools.tools])
               res = await session.call_tool(
                   "check_spec_compliance",
                   arguments={"spec_path": "data/switchgear_480v/spec.md", "submittal_path": "data/switchgear_480v/submittal_a.md"},
               )
               print("OUTPUT:", res.content[0].text)

   asyncio.run(main())
   '
   ```

2. **Capture Log Evidence**
   Read the latest line(s) of `logs/runs.jsonl` and confirm a matching record was appended with `specialist`, `review_status`, `model`, `input_tokens`, `output_tokens`, `cost_usd`, and `latency_ms`.

3. **Validate Contract**
   Confirm in the captured output:
   - Valid JSON matching `AgentResult` (`specialist`, `review_status`, `confidence`, `findings`, `data`, `metrics`).
   - Every finding in `findings` has at least one `Source` (`document`, `location`).
   - `review_status` is `"needs_human_review"` if `confidence < 0.75` or any finding has `confidence < 0.75`.

4. **Report Evidence**
   Include the exact tool name, JSON output snippet, and `logs/runs.jsonl` line in your final verification summary.
