"""Python 3.13 + PyTorch CUDA on the A2000: mixed precision training, checkpoint and exact resume, memory figures."""
import os, sys, time, torch, pynvml as N
from torch import nn
d = "cuda"; print("python", sys.version.split()[0], "torch", torch.__version__, "cuda", torch.version.cuda, "| nccl", torch.distributed.is_nccl_available(), "gloo", torch.distributed.is_gloo_available(), flush=True)
def make():
    torch.manual_seed(0); c = lambda i, o: nn.Sequential(nn.Conv2d(i, o, 3, padding=1), nn.BatchNorm2d(o), nn.ReLU())
    m = nn.Sequential(c(3, 64), c(64, 128), nn.MaxPool2d(2), c(128, 256), nn.AdaptiveAvgPool2d(1), nn.Flatten(), nn.Linear(256, 10)).to(d)
    return m, torch.optim.AdamW(m.parameters(), 1e-3), torch.amp.GradScaler(d)
x = torch.randn(256, 3, 32, 32, device=d); y = torch.randint(0, 10, (256,), device=d)
def step(m, o, g):
    with torch.autocast(d, torch.float16): l = nn.functional.cross_entropy(m(x), y)
    o.zero_grad(); g.scale(l).backward(); g.step(o); g.update(); return l.item()
torch.backends.cudnn.benchmark = False; torch.use_deterministic_algorithms(True)
a = make(); t = time.time(); losses = [step(*a) for _ in range(20)]
torch.save({k: v.state_dict() for k, v in zip("mog", a)}, "/tmp/c.pt"); want = [step(*a) for _ in range(20)]
b = make(); s = torch.load("/tmp/c.pt", weights_only=True); [v.load_state_dict(s[k]) for k, v in zip("mog", b)]
got = [step(*b) for _ in range(20)]; print("loss %.3f -> %.4f" % (losses[0], want[-1]), "| 20 steps after resume identical:", got == want)
n = 0; t = time.time()
while time.time() - t < 10: step(*a); n += 1
print("samples/s %.0f" % (n * 256 / (time.time() - t)))
N.nvmlInit(); u = N.nvmlDeviceGetMemoryInfo(N.nvmlDeviceGetHandleByIndex(0)).used; M = 2**20
print("MiB: allocated %d, reserved %d, whole device by NVML %d" % (torch.cuda.max_memory_allocated() / M, torch.cuda.max_memory_reserved() / M, u / M))
try: torch.empty(5 << 30, dtype=torch.uint8, device=d)
except torch.OutOfMemoryError as e: print("out of memory is a separate exception type:", type(e).__name__)
