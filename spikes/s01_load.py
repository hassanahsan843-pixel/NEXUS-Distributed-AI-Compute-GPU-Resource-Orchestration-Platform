"""A real compute load without PyTorch: a floating-point kernel in PTX, launched repeatedly for SECONDS, holding MIB of memory."""
import ctypes as C, sys, time
PTX = b"""
.version 7.0
.target sm_70
.address_size 64
.visible .entry burn(.param .u64 buf) {
  .reg .u64 %a, %o; .reg .u32 %x, %y, %w, %i; .reg .f32 %f, %g; .reg .pred %p;
  ld.param.u64 %a, [buf]; mov.u32 %x, %tid.x; mov.u32 %y, %ctaid.x; mov.u32 %w, %ntid.x; mad.lo.u32 %x, %y, %w, %x;
  mul.wide.u32 %o, %x, 4; add.u64 %a, %a, %o; ld.global.f32 %f, [%a]; mov.f32 %g, 0f3F7FFFFE; mov.u32 %i, 0;
L: fma.rn.f32 %f, %f, %g, %g; fma.rn.f32 %f, %f, %g, %g; fma.rn.f32 %f, %f, %g, %g; fma.rn.f32 %f, %f, %g, %g;
  add.u32 %i, %i, 1; setp.lt.u32 %p, %i, 20000; @%p bra L;
  st.global.f32 [%a], %f; ret; }
"""
cu = C.CDLL("libcuda.so.1")
def ok(rc, what):
    if rc: raise SystemExit(f"FAIL {what}: CUDA error {rc}")
sec, mib = float(sys.argv[1]), int(sys.argv[2]); ctx, mod, fn, buf, dev = C.c_void_p(), C.c_void_p(), C.c_void_p(), C.c_uint64(), C.c_int()
ok(cu.cuInit(0), "init"); ok(cu.cuDeviceGet(C.byref(dev), 0), "device"); ok(cu.cuCtxCreate_v2(C.byref(ctx), 0, dev), "context")
ok(cu.cuModuleLoadData(C.byref(mod), PTX), "module"); ok(cu.cuModuleGetFunction(C.byref(fn), mod, b"burn"), "function")
ok(cu.cuMemAlloc_v2(C.byref(buf), C.c_size_t(mib << 20)), "allocate"); ok(cu.cuMemsetD32_v2(buf, 0, C.c_size_t(mib << 18)), "clear")
args = (C.c_void_p * 1)(C.cast(C.pointer(buf), C.c_void_p)); n = 0; t = time.time(); print("start", round(t, 1), flush=True)
while time.time() - t < sec:
    ok(cu.cuLaunchKernel(fn, 4096, 1, 1, 256, 1, 1, 0, C.c_void_p(0), args, C.c_void_p(0)), "launch"); ok(cu.cuCtxSynchronize(), "wait"); n += 1
print("end", round(time.time(), 1), "launches", n, "rate %.2f TFLOP/s" % (n * 4096 * 256 * 20000 * 8 / (time.time() - t) / 1e12))
