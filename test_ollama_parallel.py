"""
Fires concurrent requests at your local Ollama server and measures
whether they actually run in parallel or silently serialize behind each
other. This matters now specifically: telegram_listener.py runs each
message's LLM call in a background thread so multiple messages can be
in flight at once, but that only helps if Ollama's OWN server-side
setting (OLLAMA_NUM_PARALLEL) is actually configured to allow it --
otherwise Ollama just queues them on its end regardless of how many
threads our own code uses.

VRAM math for your 8GB RTX 3070 Ti with qwen3:8b specifically (from the
debug log captured earlier in this project): the model + one request's
context costs about 5.2GB. Each ADDITIONAL concurrent request needs
roughly another ~0.7GB (KV cache + compute buffer; model weights
themselves are shared, not duplicated per request). That leaves roughly
2.8GB of headroom -- enough for about 3-4 additional concurrent slots.
Start conservative (3) and only push higher if this script confirms it's
stable with no errors.

Setup:
    1. Stop any currently running Ollama (tray app: right-click -> Quit).
    2. Start it with parallelism enabled:
         $env:OLLAMA_NUM_PARALLEL="3"
         & "$env:LOCALAPPDATA/Programs/Ollama/ollama.exe" serve
    3. In another terminal (venv activated):
         python test_ollama_parallel.py
"""
import asyncio
import time

import httpx

from config import CONFIG

OLLAMA_HOST = CONFIG.llm.host
MODEL = CONFIG.llm.model
NUM_PARALLEL = 3  # match whatever you set OLLAMA_NUM_PARALLEL to
TIMEOUT = CONFIG.llm.request_timeout_sec

TEST_PROMPT = "Reply with exactly one word: done."


async def single_request(client: httpx.AsyncClient, idx: int) -> dict:
    start = time.perf_counter()
    resp = await client.post(
        f"{OLLAMA_HOST}/api/generate",
        json={"model": MODEL, "prompt": TEST_PROMPT, "stream": False},
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    elapsed = time.perf_counter() - start
    return {"idx": idx, "elapsed": elapsed}


async def run_batch(n_requests: int):
    async with httpx.AsyncClient() as client:
        # Warm-up call so model load time doesn't pollute the measurement.
        await single_request(client, -1)

        start = time.perf_counter()
        results = await asyncio.gather(*[single_request(client, i) for i in range(n_requests)])
        total_wall_time = time.perf_counter() - start

    avg_individual = sum(r["elapsed"] for r in results) / len(results)
    return results, total_wall_time, avg_individual


def main():
    n = NUM_PARALLEL * 2  # deliberately over-subscribe to see queueing kick in if it exists
    print(f"Firing {n} concurrent requests at {OLLAMA_HOST} "
          f"(model={MODEL}, testing against OLLAMA_NUM_PARALLEL={NUM_PARALLEL})\n")

    results, total_wall_time, avg_individual = asyncio.run(run_batch(n))

    for r in sorted(results, key=lambda x: x["idx"]):
        print(f"  request {r['idx']:>2}: {r['elapsed']:.2f}s")

    serial_estimate = avg_individual * n
    speedup = serial_estimate / total_wall_time if total_wall_time else 0

    print(f"\nAvg individual latency : {avg_individual:.2f}s")
    print(f"Estimated serial time   : {serial_estimate:.2f}s  (avg x {n} requests)")
    print(f"Actual wall-clock time  : {total_wall_time:.2f}s")
    print(f"Observed speedup        : {speedup:.1f}x")

    if speedup > NUM_PARALLEL * 0.5:
        print("\nPASS -- parallelism confirmed, requests are not serializing behind each other.")
    else:
        print(
            "\nWARN -- little to no speedup observed. Check that OLLAMA_NUM_PARALLEL was set "
            "*before* `ollama serve` was started, and that your GPU has enough VRAM for "
            f"{NUM_PARALLEL} concurrent contexts of {MODEL}."
        )


if __name__ == "__main__":
    main()
