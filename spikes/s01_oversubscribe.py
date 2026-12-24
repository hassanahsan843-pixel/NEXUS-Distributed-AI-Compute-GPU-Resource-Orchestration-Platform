"""Does a GPU allocation larger than the card fail on WSL2? And does PyTorch's own limit give a proper error?"""
import time, torch, pynvml as N
N.nvmlInit(); h = N.nvmlDeviceGetHandleByIndex(0); used = lambda: N.nvmlDeviceGetMemoryInfo(h).used >> 20
print("card MiB", torch.cuda.get_device_properties(0).total_memory >> 20, "free/total by CUDA", [v >> 20 for v in torch.cuda.mem_get_info()])
def speed(t):
    torch.cuda.synchronize(); s = time.time()
    for _ in range(3): t.add_(1)
    torch.cuda.synchronize(); return round(3 * t.numel() / 2**30 / (time.time() - s), 1)
small = torch.zeros(1 << 30, dtype=torch.uint8, device="cuda"); print("1 GiB: %.1f GiB/s, NVML used %d MiB" % (speed(small), used())); del small; torch.cuda.empty_cache()
try:
    big = torch.zeros(5 << 30, dtype=torch.uint8, device="cuda"); v = speed(big)
    print("5 GiB: allocated and written, all correct:", bool((big[::4096] == 3).all()), "| %.1f GiB/s, NVML used %d MiB" % (v, used())); del big
except torch.OutOfMemoryError as e: print("5 GiB: OutOfMemoryError")
torch.cuda.empty_cache(); torch.cuda.set_per_process_memory_fraction(0.8)
try: torch.empty(int(3.5 * 2**30), dtype=torch.uint8, device="cuda"); print("limit 0.8: 3.5 GiB allocated")
except torch.OutOfMemoryError as e: print("limit 0.8: 3.5 GiB gives", type(e).__name__)
