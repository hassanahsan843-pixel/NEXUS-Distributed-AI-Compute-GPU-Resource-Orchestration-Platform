"""Compares idle, load and host values from the output folder of s01_run.sh."""
import json, re, sys
d = sys.argv[1]; R = [json.loads(l) for l in open(d + "/agent.jsonl")]; print(R.pop())
a, b = map(float, re.findall(r"(?:start|end) ([\d.]+)", open(d + "/load.txt").read()))
idle, load = [r for r in R if r["t"] < a - 3], [r for r in R if a + 3 < r["t"] < b - 1]
def f(S, k):
    v = [r[k] for r in S]
    return (round(min(v), 1), round(max(v), 1)) if v and all(isinstance(x, (int, float)) for x in v) else sorted({str(x) for x in v})[:3]
for k in R[0]:
    if k != "t": print(f"{k:18} idle {f(idle, k)}   load {f(load, k)}")
H = [[float(x) for x in l.split(",")] for l in open(d + "/host.csv")]; H = [h for h in H if a + 3 < h[0] < b - 1]
for i, n in enumerate(("mem_used", "util_gpu", "temperature", "power"), 1): print("host nvidia-smi", n, min(h[i] for h in H), max(h[i] for h in H))
