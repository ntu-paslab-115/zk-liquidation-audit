#!/usr/bin/env python3
"""Apply pinned resource-lifetime fixes to local copies, never the Go module cache."""
import argparse,hashlib,json,subprocess
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cpp',type=Path);a=p.parse_args()
root=Path(__file__).resolve().parents[2]
module=Path(subprocess.check_output(['go','-C',str(root/'prover'),'list','-m','-f','{{.Dir}}','github.com/consensys/gnark'],text=True).strip())
original=module/'backend/groth16/bn254/icicle/icicle.go'
source=original.read_text()
if hashlib.sha256(source.encode()).hexdigest()!='f2e2a0b4f53bca2cada933da94aaf4f9b9750d02e032c98d59bc02175dc319bc':
    raise SystemExit('Unsupported gnark source; review the lifetime patch for this version')
old='\t\ticicle_runtime.SynchronizeStream(scalarsStream)'
new='''\t\tif err := icicle_runtime.SynchronizeStream(scalarsStream); err != icicle_runtime.Success {
\t\t\tpanic(fmt.Sprintf("synchronize NTT stream: %s", err.AsString()))
\t\t}
\t\tif err := icicle_runtime.DestroyStream(scalarsStream); err != icicle_runtime.Success {
\t\t\tpanic(fmt.Sprintf("destroy NTT stream: %s", err.AsString()))
\t\t}'''
assert source.count(old)==1
out=root/'out/gnark-overlay';out.mkdir(parents=True,exist_ok=True)
patched=out/'icicle.go';patched.write_text(source.replace(old,new))
device_original=module/'backend/groth16/bn254/icicle/device.go'
device_source=device_original.read_text()
if hashlib.sha256(device_source.encode()).hexdigest()!='3ff9709b52c0c3f227e12cdb70ab20534eb3a079f5eabcec7e5ba2e78bc62a21':
    raise SystemExit('Unsupported gnark device source; review bounded warmup for this version')
device_source=device_source.replace('\t\ticicle_runtime.RunOnDevice(&device, func(args ...any) {',
    '\t\tdone := make(chan struct{})\n\t\ticicle_runtime.RunOnDevice(&device, func(args ...any) {\n\t\t\tdefer close(done)')
warm_old='''\t\t\terr = icicle_runtime.WarmUpDevice(stream)
\t\t\tif err != icicle_runtime.Success {
\t\t\t\tpanic(fmt.Sprintf("ICICLE device warmup error: %s", err.AsString()))
\t\t\t}'''
warm_new='''\t\t\t// The upstream half-free-memory warmup races between resident provers.
\t\t\t// Real proof warmups exercise the actual working set before measurements.
\t\t\tmem, err := icicle_runtime.MallocAsync(64 << 20, stream)
\t\t\tif err != icicle_runtime.Success {
\t\t\t\tpanic(fmt.Sprintf("ICICLE bounded warmup allocation: %s", err.AsString()))
\t\t\t}
\t\t\tif err = icicle_runtime.FreeAsync(mem, stream); err != icicle_runtime.Success {
\t\t\t\tpanic(fmt.Sprintf("ICICLE warmup free: %s", err.AsString()))
\t\t\t}
\t\t\tif err = icicle_runtime.SynchronizeStream(stream); err != icicle_runtime.Success {
\t\t\t\tpanic(fmt.Sprintf("ICICLE warmup synchronize: %s", err.AsString()))
\t\t\t}
\t\t\tif err = icicle_runtime.DestroyStream(stream); err != icicle_runtime.Success {
\t\t\t\tpanic(fmt.Sprintf("ICICLE warmup destroy: %s", err.AsString()))
\t\t\t}'''
assert device_source.count(warm_old)==1
device_source=device_source.replace(warm_old,warm_new).replace('\n\t\t})\n\t})', '\n\t\t})\n\t\t<-done\n\t})')
device_patched=out/'device.go';device_patched.write_text(device_source)
(out/'overlay.json').write_text(json.dumps({'Replace':{str(original):str(patched),str(device_original):str(device_patched)}},indent=2)+'\n')
if a.cpp:
    icicle=Path(subprocess.check_output(['go','-C',str(root/'prover'),'list','-m','-f','{{.Dir}}','github.com/ingonyama-zk/icicle-gnark/v3'],text=True).strip())
    relative=Path('backend/cuda/src/msm/cuda_msm.cuh')
    pristine=(icicle/'icicle'/relative).read_text()
    if hashlib.sha256(pristine.encode()).hexdigest()!='1a95dfcc4efff78aa7795d49ce7279c696adaf3802cd0dc7727ad38e0c2a985a':
        raise SystemExit('Unsupported ICICLE source; review the lifetime patch for this version')
    marker='            CHK_IF_RETURN(cudaStreamDestroy(stream_reduction));'
    replacement=marker+'\n            CHK_IF_RETURN(cudaEventDestroy(event_finished_reduction));'
    event_fixed=pristine.replace(marker,replacement)
    start=event_fixed.index('      auto cleanup = [stream_points,')
    dispatch_start=event_fixed.index('      if (!is_async)',start)
    end=event_fixed.index('\n\n      return CHK_LAST();',dispatch_start)
    cleanup=event_fixed[start:dispatch_start]
    dispatch=event_fixed[dispatch_start:end]
    final=event_fixed.replace(cleanup,'')
    final=final.replace('      if (return_buckets) {',cleanup+'      if (return_buckets) {')
    early='        if (d_allocated_points && !return_processed_points) CHK_IF_RETURN(cudaFreeAsync(d_allocated_points, stream));\n        return CHK_LAST();'
    assert final.count(early)==1
    early_fixed=early.replace('        return CHK_LAST();','\n'.join('  '+line for line in dispatch.splitlines())+'\n        return CHK_LAST();')
    final=final.replace(early,early_fixed)
    file=a.cpp/relative
    if file.read_text() not in (pristine,event_fixed,final):
        raise SystemExit('Local ICICLE source has other edits; refusing to overwrite')
    file.write_text(final)
print(out/'overlay.json')
