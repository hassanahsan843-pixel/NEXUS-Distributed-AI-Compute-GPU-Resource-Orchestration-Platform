"""Uses the CUDA driver directly, without PyTorch: allocate, fill on the GPU, copy back, compare."""
import ctypes as C, os
cu = C.CDLL("libcuda.so.1")
def ok(rc, what):
    if rc: raise SystemExit(f"FAIL {what}: CUDA error {rc}")
n, dev, ctx, ptr, free, total, ver = C.c_int(), C.c_int(), C.c_void_p(), C.c_uint64(), C.c_size_t(), C.c_size_t(), C.c_int()
ok(cu.cuInit(0), "cuInit"); ok(cu.cuDeviceGetCount(C.byref(n)), "count"); cu.cuDriverGetVersion(C.byref(ver))
ok(cu.cuDeviceGet(C.byref(dev), 0), "device"); name = C.create_string_buffer(99); cu.cuDeviceGetName(name, 99, dev)
uuid = (C.c_ubyte * 16)(); cu.cuDeviceGetUuid_v2(uuid, dev)
h = bytes(uuid).hex(); print("devices:", n.value, "|", name.value.decode(), "| driver CUDA", ver.value / 1000)
print("uuid matches the assignment:", "GPU-" + "-".join((h[:8], h[8:12], h[12:16], h[16:20], h[20:])) == os.environ.get("EXPECT_UUID"))
ok(cu.cuCtxCreate_v2(C.byref(ctx), 0, dev), "context"); cu.cuMemGetInfo_v2(C.byref(free), C.byref(total))
N = 256 << 20; ok(cu.cuMemAlloc_v2(C.byref(ptr), C.c_size_t(N)), "allocate"); ok(cu.cuMemsetD8_v2(ptr, C.c_ubyte(0x5A), C.c_size_t(N)), "fill")
buf = (C.c_ubyte * N)(); ok(cu.cuMemcpyDtoH_v2(buf, ptr, C.c_size_t(N)), "copy back")
print("256 MiB filled on the GPU and read back:", bytes(buf) == b"\x5a" * N, "| memory", total.value >> 20, "MiB")
print("uid:", os.getuid(), "| visible devices:", [d for d in os.listdir("/dev") if "nvidia" in d or d == "dxg"])
