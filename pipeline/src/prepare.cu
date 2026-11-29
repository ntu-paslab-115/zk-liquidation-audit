// Member 4: reusable pinned staging, one shared SoA upload, and event-ordered streams.
#include "merkle.h"
#include "witness.h"
#include <chrono>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <vector>

#define CU(call) do { auto cuda_status_ = (call); if (cuda_status_ != cudaSuccess) throw std::runtime_error(\
  std::string(#call) + ": " + cudaGetErrorString(cuda_status_)); } while (0)
using Clock = std::chrono::steady_clock;
double ms(Clock::time_point t) { return std::chrono::duration<double, std::milli>(Clock::now()-t).count(); }
struct Stream {
  cudaStream_t s{};
  Stream() { CU(cudaStreamCreateWithFlags(&s, cudaStreamNonBlocking)); }
  ~Stream() { cudaStreamDestroy(s); }
  operator cudaStream_t() const { return s; }
};
struct Event {
  cudaEvent_t e{};
  Event() { CU(cudaEventCreate(&e)); }
  ~Event() { cudaEventDestroy(e); }
  operator cudaEvent_t() const { return e; }
};
struct Buffer {
  void* p{}; bool host;
  Buffer(size_t n, bool h=false): host(h) {
    if (host) { CU(cudaMallocHost(&p,n)); } else { CU(cudaMalloc(&p,n)); }
  }
  ~Buffer() { if(host) cudaFreeHost(p); else cudaFree(p); }
  template<class T> T* as() { return static_cast<T*>(p); }
};
// Fr is standard-form little-endian limbs; gnark uses 32 big-endian bytes.
__global__ void patch_root(const Fr* root, uint8_t* body) {
  int b = threadIdx.x;
  if(b < 32) body[b] = uint8_t(root->limb[(31-b)/8] >> (((31-b)%8)*8));
}
struct Prepared {
  double load_ms{}, h2d_ms{}, merkle_ms{}, witness_ms{}, d2h_ms{}, gpu_ms{}, write_ms{}, wall_ms{};
  int unhealthy{}; std::string root;
};
class Prepare {
  int n; size_t acc_bytes, body_bytes;
  Buffer hacc, dacc, tree, body, bad, hbody, hbad, hroot;
  Stream transfer, merkle, witness;
  Event start, uploaded, mstart, mdone, wstart, wdone, copy_start, done;
  zkla::AccountsDev view;
public:
  explicit Prepare(int count): n(count), acc_bytes(size_t(n)*33), body_bytes(zkla::witness_body_bytes(n)),
    hacc(acc_bytes,true), dacc(acc_bytes), tree((2*size_t(n)-1)*sizeof(Fr)),
    body(body_bytes), bad(sizeof(int)), hbody(body_bytes,true), hbad(sizeof(int),true), hroot(32,true) {
    auto* b=dacc.as<uint8_t>(); size_t u=size_t(n)*8;
    view={n,reinterpret_cast<uint64_t*>(b),reinterpret_cast<uint64_t*>(b+u),
      reinterpret_cast<uint64_t*>(b+2*u),reinterpret_cast<uint64_t*>(b+3*u),b+4*u};
  }
  ~Prepare() { cudaStreamSynchronize(transfer); cudaStreamSynchronize(merkle); cudaStreamSynchronize(witness); }
  Prepared run(const std::string& input, const std::string& output, bool overlap) {
    Prepared r; auto t=Clock::now(); auto h=zkla::load_accounts(input);
    if(h.n!=n) throw std::runtime_error("account count differs from worker capacity");
    auto* b=hacc.as<uint8_t>(); size_t u=size_t(n)*8;
    std::memcpy(b,h.id.data(),u); std::memcpy(b+u,h.collateral.data(),u);
    std::memcpy(b+2*u,h.size_abs.data(),u); std::memcpy(b+3*u,h.entry_price.data(),u);
    std::memcpy(b+4*u,h.is_short.data(),n); r.load_ms=ms(t);
    CU(cudaEventRecord(start,transfer));
    CU(cudaMemcpyAsync(dacc.p,hacc.p,acc_bytes,cudaMemcpyHostToDevice,transfer));
    CU(cudaEventRecord(uploaded,transfer));
    CU(cudaStreamWaitEvent(merkle,uploaded,0)); CU(cudaEventRecord(mstart,merkle));
    MerkleAccountsSoA soa={view.id,view.collateral,view.size_abs,view.entry_price,view.is_short};
    if(build_merkle_soa(&soa,n,tree.as<Fr>(),merkle)!=MERKLE_OK) throw std::runtime_error("build_merkle_soa failed");
    CU(cudaEventRecord(mdone,merkle));
    if(!overlap) {
      CU(cudaMemcpyAsync(hroot.p,tree.as<Fr>()+2*n-2,32,cudaMemcpyDeviceToHost,merkle));
      CU(cudaStreamSynchronize(merkle));
      auto root=*hroot.as<Fr>(); auto* bytes=hroot.as<uint8_t>();
      for(int i=0;i<32;++i) bytes[i]=uint8_t(root.limb[(31-i)/8] >> (((31-i)%8)*8));
    }
    CU(cudaStreamWaitEvent(witness,uploaded,0)); CU(cudaEventRecord(wstart,witness));
    zkla::gen_witness(view,h.price,h.block_number,overlap?nullptr:hroot.as<uint8_t>(),
      body.as<uint8_t>(),bad.as<int>(),witness);
    CU(cudaEventRecord(wdone,witness));
    CU(cudaStreamWaitEvent(transfer,mdone,0)); CU(cudaStreamWaitEvent(transfer,wdone,0));
    if(overlap) {
      patch_root<<<1,32,0,transfer>>>(tree.as<Fr>()+2*n-2,body.as<uint8_t>());
      CU(cudaGetLastError());
    }
    CU(cudaEventRecord(copy_start,transfer));
    CU(cudaMemcpyAsync(hbody.p,body.p,body_bytes,cudaMemcpyDeviceToHost,transfer));
    CU(cudaMemcpyAsync(hbad.p,bad.p,sizeof(int),cudaMemcpyDeviceToHost,transfer));
    CU(cudaEventRecord(done,transfer)); CU(cudaEventSynchronize(done));
    auto elapsed=[](cudaEvent_t a,cudaEvent_t b) { float v; CU(cudaEventElapsedTime(&v,a,b)); return double(v); };
    r.h2d_ms=elapsed(start,uploaded); r.merkle_ms=elapsed(mstart,mdone);
    r.witness_ms=elapsed(wstart,wdone); r.d2h_ms=elapsed(copy_start,done); r.gpu_ms=elapsed(start,done);
    r.unhealthy=*hbad.as<int>(); std::ostringstream hex;
    for(int i=0;i<32;++i) hex<<std::hex<<std::setw(2)<<std::setfill('0')<<int(hbody.as<uint8_t>()[i]);
    r.root=hex.str(); auto wt=Clock::now();
    // Fail closed. The scheduler uses fresh output directories, so no stale proof can pass.
    if(!r.unhealthy) {
      uint8_t header[12]; zkla::witness_header(n,header);
      std::ofstream f(output,std::ios::binary|std::ios::trunc);
      f.write(reinterpret_cast<char*>(header),12); f.write(hbody.as<char>(),body_bytes); f.close();
      if(!f) throw std::runtime_error("cannot write witness: "+output);
    }
    r.write_ms=ms(wt); r.wall_ms=ms(t); return r;
  }
};
void emit(const Prepared& r) {
  std::cout<<std::setprecision(10)<<"{\"root\":\""<<r.root<<"\",\"unhealthy\":"<<r.unhealthy
    <<",\"load_ms\":"<<r.load_ms<<",\"h2d_ms\":"<<r.h2d_ms<<",\"merkle_ms\":"<<r.merkle_ms
    <<",\"witness_ms\":"<<r.witness_ms<<",\"d2h_ms\":"<<r.d2h_ms<<",\"gpu_ms\":"<<r.gpu_ms
    <<",\"write_ms\":"<<r.write_ms<<",\"wall_ms\":"<<r.wall_ms<<"}"<<std::endl;
}
int main(int argc,char** argv) {
  try {
    if(argc!=4) throw std::runtime_error("usage: prepare_worker N serial|overlap DEVICE (stdin: quoted input/output paths)");
    int n=std::stoi(argv[1]); if(n<1 || n>65536 || (n&(n-1))) throw std::runtime_error("invalid N");
    std::string mode=argv[2]; if(mode!="serial" && mode!="overlap") throw std::runtime_error("invalid mode");
    CU(cudaSetDevice(std::stoi(argv[3]))); Prepare p(n);
    std::cout<<"{\"ready\":true}"<<std::endl;
    std::string line,input,output;
    while(std::getline(std::cin,line)) {
      std::istringstream in(line); if(!(in>>std::quoted(input)>>std::quoted(output))) throw std::runtime_error("invalid request");
      emit(p.run(input,output,mode=="overlap"));
    }
  } catch(const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; }
}
