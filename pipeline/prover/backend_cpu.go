//go:build !icicle

package main

const gpuEnabled = false

func configureCUDAWait(mode string) {}
