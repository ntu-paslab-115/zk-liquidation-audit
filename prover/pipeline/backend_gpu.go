//go:build icicle

package main

/*
#cgo LDFLAGS: -ldl
#include <dlfcn.h>
// Driver API declarations keep this adapter independent of toolkit include paths.
// The handle stays loaded for the process lifetime, including the primary context.
static int configure_cuda_sleep(void) {
    static void *driver;
    driver = dlopen("libcuda.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!driver) return -1;
    int (*init)(unsigned int) = dlsym(driver, "cuInit");
    int (*get_device)(int*, int) = dlsym(driver, "cuDeviceGet");
    int (*get_state)(int, unsigned int*, int*) = dlsym(driver, "cuDevicePrimaryCtxGetState");
    int (*set_flags)(int, unsigned int) = dlsym(driver, "cuDevicePrimaryCtxSetFlags_v2");
    if (!set_flags) set_flags = dlsym(driver, "cuDevicePrimaryCtxSetFlags");
    if (!init || !get_device || !set_flags || !get_state) return -2;
    int device, error = init(0);
    if (error) return error;
    error = get_device(&device, 0);
    if (error) return error;
    // CU_CTX_SCHED_BLOCKING_SYNC: sleep the host thread during GPU waits.
    error = set_flags(device, 0x04);
    if (error) return error;
    unsigned int flags;
    int active;
    error = get_state(device, &flags, &active);
    if (error) return error;
    return (flags & 0x07) == 0x04 ? 0 : -3;
}
*/
import "C"

import "fmt"

const gpuEnabled = true

func configureCUDAWait(mode string) {
	if mode == "sleep" {
		if result := C.configure_cuda_sleep(); result != 0 {
			panic(fmt.Sprintf("configure CUDA host wait: driver error %d", int(result)))
		}
	}
}
