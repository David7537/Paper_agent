"""Lanza un banco de preguntas contra la API para poblar /admin y comparar modelos.

    python scripts/eval.py scripts/preguntas.txt --backend ollama --url http://localhost:8080
"""
import argparse
import json
import statistics
import time
import urllib.request


def post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read())


ap = argparse.ArgumentParser()
ap.add_argument("file")
ap.add_argument("--backend", default=None)
ap.add_argument("--url", default="http://localhost:8080")
a = ap.parse_args()

qs = [l.strip() for l in open(a.file, encoding="utf-8") if l.strip() and not l.startswith("#")]
lat = []
for q in qs:
    t = time.time()
    try:
        r = post(f"{a.url}/api/ask", {"question": q, "backend": a.backend})
        s = r["stats"]
        lat.append(s["latency_ms"])
        print(f"{s['latency_ms']:>7} ms | in {s['input_tokens']:>5} | out {s['output_tokens']:>4} | "
              f"fuentes {len(r['sources'])} | {q[:70]}")
    except Exception as e:  # noqa: BLE001
        print(f"ERROR ({time.time() - t:.0f}s) {q[:70]}: {e}")
if lat:
    print(f"\nN={len(lat)}  promedio={statistics.mean(lat):.0f} ms  mediana={statistics.median(lat):.0f} ms")
