"""A real compute load without PyTorch: a kernel in PTX, launched for SECONDS, holding MIB of memory."""

import ctypes
import sys
import time

PTX = b"""
.version 7.0
.target sm_70
.address_size 64
.visible .entry burn(.param .u64 buf) {
  .reg .u64 %a, %o; .reg .u32 %x, %y, %w, %i; .reg .f32 %f, %g; .reg .pred %p;
  ld.param.u64 %a, [buf];
  mov.u32 %x, %tid.x; mov.u32 %y, %ctaid.x; mov.u32 %w, %ntid.x; mad.lo.u32 %x, %y, %w, %x;
  mul.wide.u32 %o, %x, 4; add.u64 %a, %a, %o; ld.global.f32 %f, [%a]; mov.f32 %g, 0f3F7FFFFE; mov.u32 %i, 0;
L: fma.rn.f32 %f, %f, %g, %g; fma.rn.f32 %f, %f, %g, %g; fma.rn.f32 %f, %f, %g, %g; fma.rn.f32 %f, %f, %g, %g;
  add.u32 %i, %i, 1; setp.lt.u32 %p, %i, 20000; @%p bra L;
  st.global.f32 [%a], %f; ret; }
"""


def main(seconds: float, mib: int) -> None:
    cuda = ctypes.CDLL("libcuda.so.1")

    def call(name: str, *arguments: object) -> None:
        if code := getattr(cuda, name)(*arguments):
            raise SystemExit(f"{name}: CUDA error {code}")

    context, module, function = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    buffer, device = ctypes.c_uint64(), ctypes.c_int()
    call("cuInit", 0)
    call("cuDeviceGet", ctypes.byref(device), 0)
    call("cuCtxCreate_v2", ctypes.byref(context), 0, device)
    call("cuModuleLoadData", ctypes.byref(module), PTX)
    call("cuModuleGetFunction", ctypes.byref(function), module, b"burn")
    call("cuMemAlloc_v2", ctypes.byref(buffer), ctypes.c_size_t(mib << 20))
    call("cuMemsetD32_v2", buffer, 0, ctypes.c_size_t(mib << 18))
    arguments = (ctypes.c_void_p * 1)(ctypes.cast(ctypes.pointer(buffer), ctypes.c_void_p))
    none, end = ctypes.c_void_p(0), time.monotonic() + seconds
    print("running", flush=True)
    while time.monotonic() < end:
        call("cuLaunchKernel", function, 4096, 1, 1, 256, 1, 1, 0, none, arguments, none)
        call("cuCtxSynchronize")


if __name__ == "__main__":
    main(float(sys.argv[1]), int(sys.argv[2]))
