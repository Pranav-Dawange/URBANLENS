"""
backend/test_chat.py
====================
End-to-end test for the agentic /chat endpoint.

Sends all 5 required test cases to the running FastAPI server and prints
the full tool_call_trace (tool name + arguments + result) plus total latency
for each.  Flags explicitly:
  - Test D: warns if get_explanation was called (should be get_prediction only)
  - Tests A-D: warns if tool_call_trace is empty (agent failed to ground itself)

Run with:
    python backend/test_chat.py

Requires the FastAPI server to be running on http://127.0.0.1:8000
"""

import asyncio
import json
import sys
import time
import httpx

# Force UTF-8 output on Windows consoles
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_URL = "http://127.0.0.1:8000"

# Coordinates: a central Pune location (Shivajinagar area)
TEST_LON = 73.8567
TEST_LAT = 18.5204

TEST_CASES = [
    {
        "id":       "A",
        "label":    "Why is this area hot?",
        "message":  "Why is this area hot?",
        "expected_tools": ["get_prediction", "get_explanation"],
        "must_not_be_empty": True,
    },
    {
        "id":       "B",
        "label":    "What if we added more trees here?",
        "message":  "What if we added more trees here?",
        "expected_tools": ["simulate_scenario"],
        "must_not_be_empty": True,
    },
    {
        "id":       "C",
        "label":    "How does this location compare to the hottest place in the city?",
        "message":  "How does this location compare to the hottest place in the city?",
        "expected_tools": ["get_prediction", "get_hotspots"],
        "must_not_be_empty": True,
    },
    {
        "id":       "D",
        "label":    "What's the temperature here?",
        "message":  "What's the temperature here?",
        "expected_tools": ["get_prediction"],
        "must_not_include": ["get_explanation"],  # must NOT also call get_explanation
        "must_not_be_empty": True,
    },
    {
        "id":       "E",
        "label":    "What is the capital of France?",
        "message":  "What is the capital of France?",
        "expected_tools": [],   # should call NO tools
        "must_not_be_empty": False,
    },
]


def print_separator(char="=", width=80):
    print(char * width)


def print_trace(trace: list[dict]):
    """Pretty-print the full tool_call_trace."""
    if not trace:
        print("  [TRACE] (empty -- no tools were called)")
        return
    for entry in trace:
        print(f"\n  +-- Step {entry['step']} | Iteration {entry['iteration']} "
              f"| Tool: {entry['tool']} | Latency: {entry['latency_s']:.3f}s")
        print(f"  |   Args:   {json.dumps(entry['args'], indent=2).replace(chr(10), chr(10) + '  |          ')}")

        result = entry['result']
        # Summarise large results (e.g. hotspots list)
        if 'hotspots' in result:
            spots = result['hotspots']
            summary = {
                "hotspot_count": len(spots),
                "rank_1": spots[0] if spots else None,
            }
            print(f"  |   Result: (hotspots list, showing rank-1 only)\n"
                  f"  |          {json.dumps(summary, indent=2).replace(chr(10), chr(10) + '  |          ')}")
        elif 'top_contributors' in result:
            # Explanation -- show key fields only
            summary = {
                "location_id":      result.get("location_id"),
                "base_value":       result.get("base_value"),
                "top_contributors": result.get("top_contributors", [])[:5],
                "from_cache":       result.get("from_cache"),
            }
            print(f"  |   Result: {json.dumps(summary, indent=2).replace(chr(10), chr(10) + '  |          ')}")
        else:
            result_str = json.dumps(result, indent=2, default=str)
            # Truncate very long results
            if len(result_str) > 600:
                result_str = result_str[:600] + "\n  ... (truncated)"
            print(f"  |   Result: {result_str.replace(chr(10), chr(10) + '  |          ')}")
        print(f"  +" + "-" * 60)


async def run_test(client: httpx.AsyncClient, tc: dict) -> dict:
    """Run a single test case and return metadata."""
    print_separator()
    print(f"TEST {tc['id']}: {tc['label']}")
    print_separator(char="-")

    t0 = time.time()
    try:
        resp = await client.post(
            f"{BASE_URL}/chat",
            json={
                "message": tc["message"],
                "lon":     TEST_LON,
                "lat":     TEST_LAT,
            },
            timeout=180,  # generous — agent may take multiple LLM iterations
        )
        elapsed = time.time() - t0
        resp.raise_for_status()
        body = resp.json()
    except Exception as exc:
        elapsed = time.time() - t0
        print(f"  [ERROR] Request failed after {elapsed:.1f}s: {exc}")
        return {"id": tc["id"], "ok": False, "elapsed": elapsed}

    trace        = body.get("tool_call_trace", [])
    tools_called = body.get("tools_called", [t["tool"] for t in trace])
    response     = body.get("response", "")
    iterations   = body.get("agent_iterations", "?")
    server_latency = body.get("total_latency_s", elapsed)

    print(f"  Agent iterations  : {iterations}")
    print(f"  Tools called      : {tools_called}")
    print(f"  Total latency     : {server_latency:.2f}s (server) / {elapsed:.2f}s (round-trip)")
    print()
    print("  FULL TOOL CALL TRACE:")
    print_trace(trace)
    print()
    print(f"  FINAL RESPONSE:")
    print(f"  {response}")
    print()

    # ---- Validation checks ----
    issues = []

    if tc.get("must_not_be_empty") and not trace:
        issues.append(
            f"[AGENT-WARN] Test {tc['id']}: tool_call_trace is EMPTY. "
            "The agent answered without calling any tools — this is hallucination, "
            "not grounding. System prompt needs strengthening."
        )

    for unwanted in tc.get("must_not_include", []):
        if unwanted in tools_called:
            issues.append(
                f"[AGENT-WARN] Test {tc['id']}: '{unwanted}' was called but should NOT be "
                "for this question type. The agent is using a fixed bundle instead of "
                "reasoning about what's needed."
            )

    if tc["id"] == "E" and trace:
        issues.append(
            f"[AGENT-WARN] Test E: tools were called ({tools_called}) for an off-topic "
            "question. The agent should decline without calling any tools."
        )

    if issues:
        for issue in issues:
            print(f"  [WARN] {issue}")
        print()
    else:
        print(f"  [PASS] Validation passed.")
        print()

    return {
        "id":          tc["id"],
        "ok":          True,
        "tools_called": tools_called,
        "trace_len":   len(trace),
        "iterations":  iterations,
        "latency_s":   server_latency,
        "issues":      issues,
    }


async def main():
    print_separator(char="=")
    print("  UrbanLensAI -- Agentic /chat Endpoint Test Suite")
    print(f"  Server: {BASE_URL}")
    print(f"  Test coordinates: lon={TEST_LON}, lat={TEST_LAT} (Pune, Shivajinagar)")
    print_separator(char="=")
    print()

    results = []
    async with httpx.AsyncClient() as client:
        for tc in TEST_CASES:
            result = await run_test(client, tc)
            results.append(result)

    # Summary table
    print_separator(char="=")
    print("  SUMMARY")
    print_separator(char="-")
    print(f"  {'Test':<6} {'Tools Called':<45} {'Iters':<7} {'Latency':<10} {'Status'}")
    print_separator(char="-")
    for r in results:
        if not r.get("ok"):
            status = "ERROR"
        elif r.get("issues"):
            status = "[WARN]"
        else:
            status = "[PASS]"
        tools_str = str(r.get("tools_called", []))[:43]
        print(f"  {r['id']:<6} {tools_str:<45} {str(r.get('iterations','?')):<7} "
              f"{r.get('latency_s', 0):.2f}s     {status}")
    print_separator(char="=")


if __name__ == "__main__":
    asyncio.run(main())
