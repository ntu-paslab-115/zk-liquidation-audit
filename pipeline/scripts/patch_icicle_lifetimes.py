#!/usr/bin/env python3
"""Apply pinned resource-lifetime fixes to local copies, never the Go module cache."""
import argparse,hashlib,json,subprocess
from pathlib import Path
def write_changed(path, value):
    if not path.exists() or path.read_text()!=value:
        path.write_text(value)
p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cpp',type=Path);a=p.parse_args()
root=Path(__file__).resolve().parents[2]
module=Path(subprocess.check_output(['go','-C',str(root/'pipeline/prover'),'list','-m','-f','{{.Dir}}','github.com/consensys/gnark'],text=True).strip())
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
source=source.replace(old,new)
# G2 reads wireValuesBDevice too. Upstream waits for KRS (and therefore G1),
# but can return the proof and free B before the independent G2 goroutine ends.
source=source.replace('\tcomputeBS2 := func() error {',
    '\tchBs2Done := make(chan struct{})\n\tcomputeBS2 := func() error {\n\t\tdefer close(chBs2Done)')
source=source.replace('\t<-computeKrsDone\n', '\t<-computeKrsDone\n\t<-chBs2Done\n')
# Finish cleanup before accepting the next request in a persistent worker.
source=source.replace('\t// free device/GPU memory that is not needed for future proofs (scalars/hpoly)\n',
    '\t// free device/GPU memory that is not needed for future proofs (scalars/hpoly)\n\tcleanupDone := make(chan struct{})\n')
source=source.replace('\t\tif err := wireValuesADevice.Free();',
    '\t\tdefer close(cleanupDone)\n\t\tif err := wireValuesADevice.Free();')
source=source.replace('\n\treturn proof, nil\n', '\n\t<-cleanupDone\n\treturn proof, nil\n')
# Publish all persistent key/domain allocations before other host threads use
# them on new streams. This barrier runs once per loaded proving key.
source=source.replace('\t<-commitmentKeysDeviceDone\n', '''\t<-commitmentKeysDeviceDone
\tdeviceReady := make(chan struct{})
\ticicle_runtime.RunOnDevice(device, func(args ...any) {
\t\tif err := icicle_runtime.DeviceSynchronize(); err != icicle_runtime.Success {
\t\t\tpanic(fmt.Sprintf("publish device key/domain: %s", err.AsString()))
\t\t}
\t\tclose(deviceReady)
\t})
\t<-deviceReady
''')
out=root/'out/gnark-overlay';out.mkdir(parents=True,exist_ok=True)
patched=out/'icicle.go';write_changed(patched,source)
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
device_patched=out/'device.go';write_changed(device_patched,device_source)
(out/'overlay.json').write_text(json.dumps({'Replace':{str(original):str(patched),str(device_original):str(device_patched)}},indent=2)+'\n')
if a.cpp:
    icicle=Path(subprocess.check_output(['go','-C',str(root/'pipeline/prover'),'list','-m','-f','{{.Dir}}','github.com/ingonyama-zk/icicle-gnark/v3'],text=True).strip())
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
    lifetime_only=final
    # Explicitly fork after allocations/initialization, then join after reduction.
    # Streams created by multi_chunked_msm are not the legacy default stream.
    final=final.replace('        cudaEvent_t event_finished_reduction;',
        '        cudaEvent_t event_finished_reduction, event_reduction_ready;')
    final=final.replace('        CHK_IF_RETURN(cudaEventCreateWithFlags(&event_finished_reduction, cudaEventDisableTiming));',
        '        CHK_IF_RETURN(cudaEventCreateWithFlags(&event_finished_reduction, cudaEventDisableTiming));\n'
        '        CHK_IF_RETURN(cudaEventCreateWithFlags(&event_reduction_ready, cudaEventDisableTiming));')
    final=final.replace('initialize_buckets_kernel<<<(target_buckets_count * batch_size + 255) / 256, 256>>>',
        'initialize_buckets_kernel<<<(target_buckets_count * batch_size + 255) / 256, 256, 0, stream>>>')
    final=final.replace('          for (unsigned j = 0; j < target_bits_count; j++) {',
        '          CHK_IF_RETURN(cudaEventRecord(event_reduction_ready, stream));\n'
        '          CHK_IF_RETURN(cudaStreamWaitEvent(stream_reduction, event_reduction_ready));\n'
        '          for (unsigned j = 0; j < target_bits_count; j++) {')
    final=final.replace('            CHK_IF_RETURN(cudaEventDestroy(event_finished_reduction));',
        '            CHK_IF_RETURN(cudaEventDestroy(event_finished_reduction));\n'
        '            CHK_IF_RETURN(cudaEventDestroy(event_reduction_ready));')
    # The large-bucket side stream reads arrays and points prepared on stream.
    # Re-recording this event at the end below supplies the reverse join edge.
    final=final.replace('      CHK_IF_RETURN(cudaEventCreateWithFlags(&event_large_buckets_accumulated, cudaEventDisableTiming));',
        '      CHK_IF_RETURN(cudaEventCreateWithFlags(&event_large_buckets_accumulated, cudaEventDisableTiming));\n'
        '      CHK_IF_RETURN(cudaEventRecord(event_large_buckets_accumulated, stream));\n'
        '      CHK_IF_RETURN(cudaStreamWaitEvent(stream_large_buckets, event_large_buckets_accumulated));')
    final=final.replace('sizeof(unsigned) * large_buckets_nof_threads, stream));',
        'sizeof(unsigned) * large_buckets_nof_threads, stream_large_buckets));')
    final=final.replace('      // the number of threads for large buckets has an extra h_nof_large_buckets term',
        '      CHK_IF_RETURN(cudaStreamSynchronize(stream_large_buckets));\n\n'
        '      // the number of threads for large buckets has an extra h_nof_large_buckets term')
    partial_sync=final
    # Join the side stream BEFORE freeing arrays it still reads. Compute Sanitizer
    # reports stream-ordered use-after-free if this wait stays after the frees.
    large_join='''      if (h_nof_large_buckets > 0 && bucket_th > 0) {
        // all the large buckets need to be accumulated before the final summation
        CHK_IF_RETURN(cudaStreamWaitEvent(stream, event_large_buckets_accumulated));
      }
'''
    assert final.count(large_join)==1
    final=final.replace(large_join,'').replace(
        '      CHK_IF_RETURN(cudaFreeAsync(d_sorted_point_indices, stream));',
        large_join+'      CHK_IF_RETURN(cudaFreeAsync(d_sorted_point_indices, stream));')
    file=a.cpp/relative
    if file.read_text() not in (pristine,event_fixed,lifetime_only,partial_sync,final):
        raise SystemExit('Local ICICLE source has other edits; refusing to overwrite')
    write_changed(file,final)
    # Persistent twiddle tables are shared by NTTs launched from many host
    # threads/streams. Allocate them synchronously during domain setup only.
    ntt_relative=Path('backend/cuda/src/ntt/mixed_radix_ntt.cu')
    ntt_pristine=(icicle/'icicle'/ntt_relative).read_text()
    if hashlib.sha256(ntt_pristine.encode()).hexdigest()!='fdd97d792d5f822da68c9cb1237a5884d64d3610dab7d13c8dadb1847cb368d2':
        raise SystemExit('Unsupported NTT source; review persistent domain allocation')
    ntt_final=ntt_pristine
    for pointer,size in [('basic_twiddles','6 * sizeof(S)'),('basic_twiddles','3 * sizeof(S)'),('w6_table','sizeof(S) * 64')]:
        ntt_final=ntt_final.replace(f'cudaMallocAsync(&{pointer}, {size}, stream)',f'cudaMalloc(&{pointer}, {size})')
    ntt_file=a.cpp/ntt_relative
    if ntt_file.read_text() not in (ntt_pristine,ntt_final):
        raise SystemExit('Local NTT source has other edits; refusing to overwrite')
    write_changed(ntt_file,ntt_final)
print(out/'overlay.json')
