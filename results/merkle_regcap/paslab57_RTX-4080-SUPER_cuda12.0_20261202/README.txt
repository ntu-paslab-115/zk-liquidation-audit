Development check on A1 (CUDA 12.0, sm_89), one run each: bench_merkle --log-min 15 --log-max 16 --variants fused --tiles 256 --layout soa,
built with nvcc directly as in baseline/scripts/build_gpu_benches.sh (cap: default; nocap: -DZKLA_FUSED_MIN_BLOCKS=1). Not for the paper.
