import json, subprocess
from pathlib import Path
dest = Path(__file__).resolve().parent
base = json.loads(Path('out/gnark-overlay/overlay.json').read_text())
module = subprocess.check_output(['go','-C','pipeline/prover','list','-m','-f','{{.Dir}}','github.com/consensys/gnark'],text=True).strip()
mapping = {str(Path(module)/('backend/'+k.split('/backend/',1)[1])):v for k,v in base['Replace'].items()}
entry = next(k for k in mapping if k.endswith('/icicle/icicle.go'))
source=Path(mapping[entry]).read_text()
needle='pk.deviceInfo = &deviceInfo{}'
assert source.count(needle)==1
source=source.replace(needle, r'''measureFree := func() *icicle_runtime.AvailableMemory {
            result := make(chan *icicle_runtime.AvailableMemory)
            icicle_runtime.RunOnDevice(device, func(args ...any) {
                if e := icicle_runtime.DeviceSynchronize(); e != icicle_runtime.Success { panic(e.AsString()) }
                m,e := icicle_runtime.GetAvailableMemory()
                if e != icicle_runtime.Success { panic(e.AsString()) }
                result <- m
            })
            return <-result
        }
        before := measureFree()
        ''' +needle)
needle='<-deviceReady'
pos=source.index(needle,source.index('func (pk *ProvingKey) setupDevicePointers'))
end=pos+len(needle)
source=source[:end]+r'''
        after := measureFree()
        commitment := 0
        for _, b := range pk.CommitmentKeysDevice.Basis {commitment += b.Cap()}
        for _, b := range pk.CommitmentKeysDevice.BasisExpSigma {commitment += b.Cap()}
        fmt.Fprintf(os.Stderr, "VRAM %d %d %d %d %d %d %d %d %d %d\n",
            before.Total, before.Free, after.Free, pk.G1Device.A.Cap(), pk.G1Device.B.Cap(),
            pk.G1Device.K.Cap(), pk.G1Device.Z.Cap(), pk.G2Device.B.Cap(), commitment, pk.DenDevice.Cap())
'''+source[end:]
patched=dest/'measured.go'
patched.write_text(source)
mapping[entry]=str(patched)
overlay=dest/'overlay.json'
overlay.write_text(json.dumps({'Replace':mapping}))
subprocess.run(['go','-C','pipeline/prover','build','-tags=icicle','-overlay='+str(overlay),'-o',str(dest/'probe'),'.'],check=True)
