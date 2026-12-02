# GPU 加速 ZK 清算完整性稽核

GPU-Accelerated ZK Liquidation Integrity Audit · 更新：2026-12-01（Asia/Taipei）

> 以 GPU 加速 Poseidon2 Merkle tree、帳戶輸入 witness 與 Groth16 proving，定期檢查帳戶快照是否全部健康，並將真證明提交到 Anvil 上的 Solidity verifier。

**目前已完成真端到端執行：Anvil 開倉 → 鏈上快照 → GPU Merkle／witness → GPU 加速 Groth16 → 鏈下驗證 → 真 proof 回鏈 → Verified。**雙 RTX 4090 配對測試共產生 288 張計時 proof，其中 144 張實際回鏈成功；結果於 **2026-12-01 00:58:53（台北時間）**完成。

這是本地測試鏈的完整技術展示。合約目前仍信任 sequencer 提交的 root，未自行驗證 root 是否涵蓋鏈上完整帳戶集合；因此不能將這次成功直接宣稱為無須信任的清算完整性協定。詳細假設見[安全模型與限制](#安全模型與限制)。

## 目錄

- [目前完成到哪裡](#目前完成到哪裡)
- [專題問題與分工](#專題問題與分工)
- [系統流程](#系統流程)
- [目錄與程式入口](#目錄與程式入口)
- [環境與固定版本](#環境與固定版本)
- [首次安裝與建置](#首次安裝與建置)
- [快速執行真端到端](#快速執行真端到端)
- [單獨執行 GPU pipeline](#單獨執行-gpu-pipeline)
- [雙卡公平配對比較](#雙卡公平配對比較)
- [背景等待 GPU](#背景等待-gpu)
- [資料格式與電路規格](#資料格式與電路規格)
- [驗證與測試](#驗證與測試)
- [本專案真端到端實測結果](#本專案真端到端實測結果)
- [成員 4 正式 pipeline 實驗結果](#成員-4-正式-pipeline-實驗結果)
- [其他模組結果與 Gas](#其他模組結果與-gas)
- [如何正確解讀效能](#如何正確解讀效能)
- [常見問題與排查](#常見問題與排查)
- [安全模型與限制](#安全模型與限制)
- [重現資料與 Git 協作](#重現資料與-git-協作)
- [後續工作](#後續工作)

## 目前完成到哪裡

| 項目 | 狀態 | 已有證據／邊界 |
| --- | --- | --- |
| GPU Poseidon2 Merkle tree | 已整合 | 共用 test vector、AoS／SoA API、各層節點比對；見 merkle_tree/ |
| GPU witness 輸出 | 已整合 | 產生 gnark 相容的二進位輸入，與 CPU／Python 參考比對 |
| Groth16 CPU／GPU proving | 已跑通 | BN254、gnark v0.14.0、icicle-gnark v3.2.2；GPU 加速 MSM／NTT，solver 仍在 CPU |
| CUDA streams、多 epoch、多 GPU pipeline | 已跑通 | 常駐 workers、bounded queue；4090 與 H100 有正式量測 |
| 真 proof 與 Solidity 介面 | 已接通 | 同一 vk 匯出 verifier；proof 轉換前再次驗證；錯 key 被拒絕 |
| Anvil → GPU → Anvil | 已實跑成功 | 144 次計時提交成功，檢查 receipt、AuditVerified event 與 Verified 狀態 |
| 同機同設定的回鏈額外成本比較 | 已完成描述性測試 | 雙 4090、24 provers、16 CPUs、3 組配對；不是顯著性實驗 |
| CPU baseline | 已完成三輪量測 | 12/2 在 A1 Xeon 量測 Merkle 與 witness 的 scalar、OpenMP 版本及 AVX-512 IFMA Merkle |
| keeper／價格崩盤長時間模擬 | 另有 mock 流程 | 原 run_mock_epoch.sh 仍用 MockVerifier，不能混同真回鏈 runner |
| 無須信任的鏈上狀態承諾 | 尚未完成 | root 與完整市場狀態的可信綁定仍需設計 |

## 專題問題與分工

永續合約市場的 keeper 在鏈下找不健康帳戶，再送上鏈清算。合約能驗證送來的帳戶是否該清算，卻無法只靠這份名單知道有沒有漏掉其他帳戶。鏈上掃描全部帳戶的 Gas 隨帳戶數成長。

本專題的電路命題是：對公開的 root、price、block_number，提供一組私有帳戶資料，證明它們重建出的 Merkle root 正確，且每個帳戶的 margin 都非負。日常 keeper 清算與定期 ZK 稽核是兩條路徑；目前新 runner 展示的是健康快照的真證明提交路徑。

| 成員 | 主要模組 | 工作 |
| --- | --- | --- |
| 1 | merkle_tree/ | GPU BN254／Poseidon2、葉節點打包、逐層與 fused Merkle、SoA 入口 |
| 2 | witness/ | 帳戶 loader、GPU margin 預檢、SoA 與 gnark witness 序列化 |
| 3 | prover/ | Circuit、Groth16、gnark／ICICLE 整合、proving 調校及公開輸入規格 |
| 4 | pipeline/ | Streams／events、常駐 workers、多 epoch／多 GPU 排程、backend 修補與效能實驗 |
| 5 | onchain/ | PerpMarket、AuditRegistry、Anvil 快照、Solidity verifier、Gas 與模擬 |
| 6 | baseline/ | 公平 CPU baseline、OpenMP／AVX-512 IFMA、scaling 與效能分析 |

MSM／NTT 的密碼學 kernel 來自 ICICLE，不能當成本組自行設計的演算法成果。本組成果包括自製 Merkle／帳戶 witness kernel、CPU baseline、整合、調校、排程與量測。兩門課使用成果時需保留模組作者歸屬。

## 系統流程

### 真端到端路徑

```mermaid
flowchart TD
    A[啟動新的 localhost Anvil] --> B[部署市場、代幣、預言機與真 verifier]
    B --> C[實際 mint、approve、openPosition]
    C --> D[固定區塊讀取全部未平倉倉位與價格]
    D --> E[accounts.json 與區塊 hash]
    E --> F[GPU preparation：共享 SoA 帳戶]
    F --> G[GPU Merkle stream]
    F --> H[GPU witness stream]
    G --> I[Event join、填入 root、下載 witness.bin]
    H --> I
    I --> J[有界佇列與多 GPU prover pool]
    J --> K[CPU solver 與 GPU MSM／NTT]
    K --> L[鏈下 Groth16 verify]
    L --> M[轉為 Solidity proof 並核對公開輸入]
    M --> N[commitSnapshot 與 submitAudit 真交易]
    N --> O[檢查 receipt、AuditVerified、Verified]
```

1. 從同一組 pipeline key 的 vk.bin 匯出 Verifier.sol，讓鏈上 verifier 和 prover 對應同一次 Setup。
2. 在新的 Anvil 開倉，讀取固定區塊的鏈上 storage，而不是用合成 JSON 冒充鏈上快照。
3. 同一份帳戶資料上傳 GPU 一次；Merkle 與 witness serialization 在不同 stream 執行，最後以 event 匯合。
4. Merkle 的輸出 root 轉成 32-byte 大端序，填入 witness 的公開輸入，再交給 prover。
5. gnark CPU solver 計算電路中間變數；ICICLE 加速 MSM、NTT 等 proving 工作。完整 prover 呼叫仍包含 CPU 時間。
6. 鏈下先 verify，轉換程式再以指定 vk 驗證並輸出 256-byte Solidity proof。
7. 以真交易 commitSnapshot、submitAudit，透過 GnarkVerifierAdapter 呼叫匯出的 Verifier。
8. 只有交易成功、事件正確且狀態為 Verified，才把此次執行標成 PASS。

### Pipeline 做了什麼

- Preparation worker 重用 device buffers、pinned host buffers、streams 與 events；熱路徑不重複配置 GPU buffers，不做 device-wide synchronization。
- 每個 epoch 有獨立 proof／witness 路徑；queue depth 限制尚未完成的工作。
- 每個 prover process 持有自己的 CUDA context 與 key，同一個 process 依序處理請求；多個 process 讓不同 epoch 的 CPU solving 與 GPU 工作交錯。
- 多進程交錯不自動等於不同 CUDA context 的 kernel 真正同時執行；需以 CUDA profiler 判斷。
- 現有交接走檔案，loader 仍會在 CPU 重算 Merkle root 做核對。
- 沒有使用 GPU P2P／NVLink 搬運；目前真回鏈比較先完成整批 proof，再逐張提交，尚未讓 GPU proving 與回鏈提交重疊。
- witness.bin 是電路輸入，不是完整 solver 的所有中間 wire values。GPU margin 預檢不能取代 circuit 的健康約束。

## 目錄與程式入口

| 路徑 | 用途 |
| --- | --- |
| [interfaces/zk_interface.json](interfaces/zk_interface.json) | 共用 Poseidon2 參數、round keys、permutation／compress／帳戶 test vector；規格優先來源 |
| [interfaces/test_vectors/](interfaces/test_vectors/) | n=2、n=4 的帳戶 JSON，包含多空與補零範例 |
| [merkle_tree/](merkle_tree/README.md) | 成員 1 的 CUDA Merkle library、測試、benchmarks |
| [witness/](witness/README.md) | 成員 2 的 CUDA witness、健康檢查、loader 與 Python verifier |
| [prover/](prover/README.md) | 成員 3 原始 circuit、CPU／GPU audit CLI 與共用 zkc |
| [pipeline/](pipeline/) | 成員 4 的排程、GPU worker、獨立 Go adapter、正式結果與論文素材 |
| [baseline/](baseline/README.md) | 成員 6 CPU baseline、測試與效能實驗 |
| [onchain/](onchain/README.md) | 成員 5 合約、Anvil、mock 模擬與真回鏈 runner |
| [onchain/scripts/run_real_epoch.py](onchain/scripts/run_real_epoch.py) | 一鍵真 E2E、可調 GPU／worker／批次設定及配對比較 |
| [onchain/scripts/compare_pipeline.py](onchain/scripts/compare_pipeline.py) | 同 pool 的 pipeline-only／with-chain 配對、GPU 佔用檢查 |
| [onchain/scripts/queue_compare.sh](onchain/scripts/queue_compare.sh) | 背景等雙卡空閒後自動開始比較 |
| [pipeline/prover/solidity.go](pipeline/prover/solidity.go) | gnark proof 轉 Solidity proof，轉換前核對 key 與公開輸入 |
| [pipeline/scripts/build_prover.sh](pipeline/scripts/build_prover.sh) | 建置 CPU adapter、修補 ICICLE 與 GPU adapter |
| [pipeline/scripts/patch_icicle_lifetimes.py](pipeline/scripts/patch_icicle_lifetimes.py) | 在本地副本／Go overlay 修補 backend，不修改 module cache |
| [tools/record_env.sh](tools/record_env.sh) | 保存硬體、編譯器、CUDA 等環境 |
| [results/e2e/](results/e2e/) | 真回鏈測試與同機配對報告 |
| [11/29 調校配置](pipeline/results/baseline-20261129/) | 4090／H100 的配對批次、protocol 與統計 |
| [12/1 固定 prover 配對比較](pipeline/results/paired-20261201/) | 同一規模固定 proposed 總 worker 數的單卡／雙卡實測 |
| [12/1 七種帳戶規模](pipeline/results/evaluation-20261201/) | 每帳戶秒數、Merkle／witness、proving 與鏈上收據 |
| build/、build-icicle/ | 忽略的 CMake 產物 |
| out/ | 忽略的 key、binary、快照、proof、receipt 與每次執行紀錄 |

頂層 CMake 建置 witness、merkle_tree、baseline。pipeline preparation 需另建，Go prover 與 Foundry 合約也有各自的建置方式；只跑頂層 CMake 不會完成所有環境。

## 環境與固定版本

### 共用版本與本次實跑版本

| 元件 | 專案要求／固定值 | 本次 paslab36 真 E2E |
| --- | --- | --- |
| 作業系統 | Linux；本文件的安裝範例以 x86_64 為主 | Linux x86_64 |
| GPU | CUDA 相容 NVIDIA GPU；雙卡比較需 2 張可用 GPU | 2× RTX 4090，單卡 24,564 MiB |
| CPU | 支援 C++17／OpenMP；效能實驗需記錄型號與 affinity | Threadripper PRO 7965WX，24 核／48 執行緒；配對限制為 16 邏輯 CPU |
| NVIDIA driver | 須能支援所選 CUDA；先確認 nvidia-smi 正常 | 595.71.05 |
| CUDA Toolkit | 正式共用工具鏈指定 **12.4**；CMake 最低接受 12.0 | 實跑建置使用 **12.6.85** |
| Go | **1.24.4**，依 Go module 固定 | 1.24.4 |
| gnark | **v0.14.0** | 相同 |
| gnark-crypto | **v0.19.0** | 相同 |
| icicle-gnark | **v3.2.2**，gnark 整合專用 repo | 相同，pipeline 修補版 |
| Python | 共用環境指定 **3.12** | 腳本以 Python 3 執行；正式重現使用共用 3.12 環境 |
| CMake／Ninja | requirements.txt：**3.31.10／1.13.2**；CMake 至少 3.28 | 使用 repo 的建置設定 |
| C++／CUDA 語言 | C++17／CUDA C++17 | 頂層 C++ 使用 GCC；ICICLE CMake 選用 clang／clang++ |
| Foundry | 本次驗證使用 **1.10.1** | forge 1.10.1 |
| Solidity compiler | 合約 pragma 至少 0.8.24；離線建置需已有相容 solc | 新橋接 EVM 測試使用 solc 0.8.39；各次以 forge-build.log 為準 |
| 證明系統 | BN254 scalar field、Groth16、Poseidon2 | 相同 |

**CUDA 12.4 是正式量測規範，CUDA 12.6 是此次本地 E2E 的實際建置版本；兩者不能混寫。**成員 4 的正式結果與本地 E2E 是不同實驗，以各自 protocol、environment record 與 build cache 為準。舊 prover README 的 Go「>=1.21」說明不足以滿足目前 go.mod，請以 Go 1.24.4 為準。

兩張 GPU 存在也不代表程式會使用兩張：看 CUDA_VISIBLE_DEVICES、--gpus、summary.json 的 gpu_count 與 prover_workers。CUDA ordinals 會在可見裝置範圍內重新編號；pipeline 以 UUID 核對，不假設 NVML index 永遠等於 CUDA ordinal。

### 開始前檢查

以下命令在 repo 根目錄執行：

```bash
nvidia-smi
go version
python3 --version
nvcc --version
cmake --version
clang --version
gcc --version
forge --version
anvil --version
cast --version
df -h . /tmp
```

需要有足夠 RAM／VRAM 放入 circuit、key 與所有常駐 prover。24 個 prover 是 24 個持有 context／key 的 process，不等於只有一份 key 的成本。所有完成 epoch 的產物會留在磁碟，queue depth 只限制未完成工作，不限制結果目錄總大小。

## 首次安裝與建置

本節命令均從 repo 根目錄開始。已安裝的工具不必重裝；變更版本先與組員協調，並更新對應規格與環境紀錄。不要直接安裝 latest 覆蓋固定版本。

### 1. Python 與建置工具

先準備 uv，再執行：

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -r requirements.txt
```

requirements.txt 目前固定 CMake／Ninja；畫圖需要 matplotlib，統計交叉驗證需要 NumPy／SciPy，這些尚未列入此檔。需要分析功能時由負責成員補齊固定版本，不要把未記錄的額外套件當成已鎖定環境。

### 2. Go 1.24.4

若已有 Go 1.24.4，把它的 bin 放到 PATH 前面即可，例如目前 paslab36 的位置：

```bash
export PATH="$HOME/go-sdk/go/bin:$HOME/.foundry/bin:$PATH"
go version
```

全新 Linux x86_64 環境也可裝在 repo 的 .go/（只在首次安裝執行）：

```bash
mkdir -p out/toolchains .go
curl -fL https://go.dev/dl/go1.24.4.linux-amd64.tar.gz -o out/toolchains/go1.24.4.tar.gz
tar -xzf out/toolchains/go1.24.4.tar.gz -C .go --strip-components=1
export PATH="$PWD/.go/bin:$PATH"
go version
```

aarch64 機器使用對應的 linux-arm64 發行檔。env.sh 只在找不到 go 時嘗試 repo-local Go；若 PATH 已有太舊的 /usr/bin/go，不會自動替換，必須自行把正確版本放前面。

### 3. CUDA 與共用 shell 環境

若系統已有相容 toolkit，選定其路徑，例如本次開發環境：

```bash
export CUDA_HOME=/usr/local/cuda-12.6
export PATH="$CUDA_HOME/bin:$PATH"
```

正式 CUDA 12.4 環境優先使用既有安裝或 Nano 5 module。沒有系統安裝時，可用原專案的 repo-local NVIDIA redist 方法：

```bash
zkla_cuda_arch=linux-x86_64
if [ "$(uname -m)" = aarch64 ]; then zkla_cuda_arch=linux-sbsa; fi
zkla_cuda_base=https://developer.download.nvidia.com/compute/cuda/redist
mkdir -p .cuda-12.4
for zkla_pkg in cuda_nvcc:12.4.131 cuda_cudart:12.4.127 cuda_cccl:12.4.127; do
  zkla_pkg_name=${zkla_pkg%%:*}
  zkla_pkg_version=${zkla_pkg##*:}
  curl -fL "$zkla_cuda_base/$zkla_pkg_name/$zkla_cuda_arch/${zkla_pkg_name}-${zkla_cuda_arch}-${zkla_pkg_version}-archive.tar.xz" \
    | tar xJ -C .cuda-12.4 --strip-components=1
done
ln -sfn lib .cuda-12.4/lib64
export CUDA_HOME="$PWD/.cuda-12.4"
export PATH="$CUDA_HOME/bin:$PATH"
```

每個新 shell 都要載入：

```bash
source env.sh
export CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
export PATH="$HOME/go-sdk/go/bin:$HOME/.foundry/bin:$PATH"
```

如果使用 repo-local Go，上面的 Go PATH 改為 $PWD/.go/bin。CUDA_HOME 從目前 nvcc 的位置推導，避免載入 prover 環境時誤用其舊版 12.6 預設值。env.sh 不會強制把 PATH 上的其他 CUDA 換成 12.4，只會警告版本差異；正式實驗前務必看 nvcc --version。

### 4. Foundry 與 Solidity

需要 forge、anvil、cast。依 [Foundry 官方安裝說明](https://getfoundry.sh/)安裝工具；本次成功版本為 1.10.1，請固定版本並確認 forge --version。新 E2E runner 以 forge build --offline 編譯此次匯出的 verifier，因此事先須有符合合約 pragma 的 solc 快取。

先準備既有合約測試環境：

```bash
export PATH="$HOME/.foundry/bin:$PATH"
cd onchain/contracts
forge install foundry-rs/forge-std --no-git
forge build
cd ../..
```

第一次 forge build 若需要下載 compiler，必須在可連線環境完成。新真 E2E 的生成合約不依賴 forge-std；上述 dependency 主要供既有 Foundry tests／scripts 使用。

### 5. 建置 Merkle、witness 與 CPU baseline

4090 的開發建置可只編譯 sm_89：

```bash
source env.sh
cmake -S . -B build -DZKLA_CUDA_ARCHS=89
cmake --build build -j 4
ctest --test-dir build --output-on-failure
```

H100 使用 -DZKLA_CUDA_ARCHS=90。跨機正式測試使用頂層預設 auto 或清楚記錄指定架構；CUDA 12.4 對更新的 Blackwell 架構採 compute_90 PTX fallback，不等於原生編譯效能。不要將只含 sm_89 的 4090 binary 直接當成 H100 build。

CPU baseline 的 omp_avx512 需要 AVX-512 F／IFMA。支援性以程式實際檢查為準，不能只看 CPU 型號名稱或假設所有 AVX-512 指令集都存在；正式 CPU 結果應在指定主機建置並量測。

### 6. 建置 pipeline preparation worker

```bash
cmake -S pipeline -B build/pipeline -DCMAKE_CUDA_ARCHITECTURES=89
cmake --build build/pipeline --target prepare_worker -j 4
ctest --test-dir build/pipeline -R '^pipeline\.' --output-on-failure
```

H100 改為 -DCMAKE_CUDA_ARCHITECTURES=90。pipeline/ 的獨立 CMake 會連到既有成員 1、2 的程式，不複製另一套演算法。

### 7. 建置 CPU／GPU prover 與修補版 ICICLE

```bash
bash pipeline/scripts/build_prover.sh cpu
bash pipeline/scripts/build_prover.sh gpu
export ICI_PREFIX="$PWD/out/icicle-install"
source pipeline/prover/env_icicle.sh
```

這會產生 out/pipeline_prover 與 out/pipeline_prover_gpu。GPU build 複製固定版本的 ICICLE C++ 原始碼到 out/icicle-src/，建立 Go overlay，使用本地 prefix 安裝，再以 -tags=icicle 建置。不需要 sudo，也不修改 Go module cache。

4090／H100 可在 build 前分別設定 ZKLA_ICICLE_ARCH=89／90；預設為 native。換 CUDA／架構／編譯器時，使用對應的全新 build 目錄或重新配置正確 cache，不混用舊產物。

修補內容包括 NTT stream／MSM event 生命週期、限制為 64 MiB 的 warmup、等待 G1／G2 結束才回收共享 buffers、large-bucket 分支依賴，以及 NTT twiddle 初始化同步。舊版 standalone prover 的連續 prove 曾有 illegal memory access；目前正式 pipeline 的 async/sleep 結果建立在這些修補上，不能只把舊 backend 的 blocking 關掉就視為相同版本。

### 8. 產生或重用完整 key set

```bash
GOMAXPROCS=8 out/pipeline_prover setup 1024 out/my-keys
```

setup 的目標目錄必須不存在；已有 out/my-keys 時直接重用，不要重新 Setup 後又繼續使用舊 verifier。完整目錄包含：

```text
out/my-keys/
  n.txt
  circuit.bin
  pk.bin
  vk.bin
```

N／circuit／公開輸入配置改變時需重新 compile／Setup，並從相同 vk 匯出新的 verifier。相同 circuit 的不同隨機 Setup 也有不同 key；只有 n 相同並不足以讓 proof 相容。onchain/gnark/keys1024/ 的既有 vk 與舊 Verifier.sol 不代表就是 out/my-keys 的同一組 key。

## 快速執行真端到端

### 已有本機環境與 key

```bash
python3 onchain/scripts/run_real_epoch.py --keys out/my-keys
```

預設行為：

| 設定 | 值 |
| --- | --- |
| Backend | gpu，失敗不退回 CPU |
| GPU | 可見 ordinal 0，1 張卡 |
| Prover | 每卡 1 個、每個 4 個 Go threads |
| 電路容量 | N=1024 |
| 實際倉位 | 8，剩餘位置補零 |
| 快照／epochs | 2 份／2 次 |
| Queue depth／warmup | 2／1；Runtime 會確保各 worker 暖機 |
| Safety／wait | async／sleep，使用修補版 backend |
| Anvil | 新的 localhost 節點、自選空閒 port、chain id 31337 |

省略 --keys 時會在此次輸出目錄 Setup 一組新的完整 key。它較慢，但仍確保 prover 與匯出 verifier 共用同一組 key。

要使用雙卡先做小批次：

```bash
CUDA_VISIBLE_DEVICES=0,1 python3 onchain/scripts/run_real_epoch.py \
  --keys out/my-keys --gpus 0,1 --provers-per-gpu 2 \
  --prover-threads 4 --queue-depth 4 --warmup 4 --epochs 4
```

--accounts 控制真正開倉數，--n 控制電路容量。可用 --accounts 1024 填滿帳戶，但會增加開倉與讀鏈交易，不應把 8 筆補零展示宣稱為已量測 1024 個非零鏈上倉位。

### 怎樣才算成功

終端會看到 [1/7] 到 [7/7]，每期印出 Verified、交易 hash 和 gas。必須同時滿足：

- GPU pipeline 確實使用 gpu backend，產生要求數量的新 proof 並通過鏈下 verify。
- 轉換時的 key hash、price、block_number 與快照一致。
- 兩筆真交易 commitSnapshot／submitAudit 的 receipt 成功。
- registry 的 snapshot 三個公開值正確，status 為 Verified，並有 AuditVerified event。
- 空白 proof 和同一期重放被拒絕。
- 根目錄 summary.json 是 status: PASS；失敗時保存 FAILED.json 並回傳非零退出碼。

### 產物

每次建立新的 out/anvil-e2e-*/，不覆蓋已提交的 source verifier／fixture：

```text
out/anvil-e2e-<unique>/
  config.json
  deployment.json
  snapshots/
    accounts-0000.json
    accounts-0000.block.json
  contracts/src/Verifier.sol
  pipeline/
    summary.json
    epochs.csv
    trace.json
    epoch-000000.bin
    epoch-000000.json
    workers/startup.json
  calldata-0000.json
  receipt-0000.json
  summary.json
```

執行結束會關閉自己啟動的 Anvil；receipt／proof／部署資料仍保留。--backend cpu 是顯式診斷選項，但 preparation 仍使用 GPU，不能把它當成完全無 GPU 模式。

## 單獨執行 GPU pipeline

不需要回鏈時，可直接使用成員 4 的入口：

```bash
python3 pipeline/scripts/gen_epochs.py --n 1024 --out out/my-epochs
CUDA_VISIBLE_DEVICES=0,1 python3 pipeline/run.py out/my-epochs/*.json \
  --keys out/my-keys --backend gpu --prover out/pipeline_prover_gpu \
  --gpus 0,1 --mode pipeline --provers-per-gpu 2 --prover-threads 4 \
  --queue-depth 8 --epochs 12 --warmup 4 --gpu-safety async --cuda-wait sleep \
  --out out/my-pipeline-run
out/pipeline_prover verify out/my-keys out/my-pipeline-run/epoch-000000.json
```

輸入產生器與執行輸出均要求新目錄。若目錄已存在，使用新名字或確認其用途；不要把舊的 summary.json 當成本次結果。

常用參數：

| 參數 | 意義 |
| --- | --- |
| --mode serial／pipeline | 逐期完成，或讓多 epoch 重疊 |
| --prep-mode serial／overlap | 獨立選 preparation 排程，供 ablation |
| --gpus | 目前 CUDA_VISIBLE_DEVICES 內的 ordinal |
| --placement shared | 所選 GPU 都可跑 proving，包含 preparation GPU |
| --placement dedicated | 多卡時將第一張保留作 preparation |
| --provers-per-gpu | 每卡常駐 proving process 數 |
| --prover-threads | 每 process 的 Go／solver budget，不是全系統 CPU allocation |
| --queue-depth | 未完成 proof 的有界佇列大小 |
| --warmup | 正式批次前的真 proof 暖機 |
| --gpu-safety async／blocking | 修補版非同步模式，或同步相容模式 |
| --cuda-wait sleep／auto | 控制 host 等 GPU 時的等待方式，不是 kernel launch 同步開關 |
| --backend none | 只做 GPU preparation，不產生 proof |
| --backend cpu | GPU preparation 加 CPU Groth16 |
| --backend gpu | GPU preparation 加 ICICLE Groth16 |

pipeline 的 verified: true 只代表鏈下 Groth16 verify 成功。要證明已回鏈，還要看真 E2E runner 的 receipt、event 和 registry 狀態。

## 雙卡公平配對比較

這是判斷「加上回鏈到底增加多少時間」的本機配對。兩邊使用同一個已初始化／暖機的 Runtime pool，僅 with-chain 額外執行 proof 轉換與回鏈。

```bash
CUDA_VISIBLE_DEVICES=0,1 python3 onchain/scripts/run_real_epoch.py \
  --compare --keys out/my-keys --gpus 0,1 \
  --provers-per-gpu 12 --prover-threads 2 --cpu-budget 16 \
  --queue-depth 48 --warmup 24 --epochs 48 --snapshot-count 4 --trials 3
```

| 控制條件 | 設定 |
| --- | --- |
| GPU | 同機 2× RTX 4090 |
| Prover | 24 個，每卡 12 個 |
| CPU | 同一組固定 16 個邏輯 CPU affinity；每 prover 2 個 threads，共享 allocation |
| 資料 | 同一組 4 份 Anvil 快照、同一組 key |
| Case 大小 | 48 epochs；每次都重新產生 proof |
| 重複 | 3 組，順序先寫入 protocol，保留所有結果 |
| pipeline-only | 成員 4 原始 Runtime.batch，只做鏈下處理 |
| with-chain | 相同 Runtime.batch，再轉換、commit、submit、檢查鏈上結果 |

每組檢查兩邊 witness bytes 完全一致；負向測試在計時前執行。總計 288 張計時 proof，其中 144 張回鏈；另有暖機 proof 與一張計時前回鏈煙霧測試。

產物增加 comparison-protocol.json、comparison-blocks.json、各 case 的 case-timing.json。summary 的 pipeline_* 指標只看共同核心；total_* 才包含額外提交。3 組結果只作描述性比較，不取代成員 4 的 8 組正式統計實驗。

## 背景等待 GPU

兩張卡忙碌時，可在可使用 GPU 的主機終端執行：

```bash
CUDA_VISIBLE_DEVICES=0,1 bash onchain/scripts/queue_compare.sh
```

此指令使用上節的 24-prover／48-epoch／3-trial 設定並加 --wait-gpus：

- nohup 背景執行，每秒查一次；兩張卡的 compute processes 都消失後繼續。
- 啟動時印出 PID、獨立的 out/compare-queue.*.log 與 tail -f 命令。
- 狀態寫在此次目錄的 gpu-wait.json；只釋出一張卡時繼續等待。
- 本 repo 的檔案鎖防止重複排隊，GPU 查詢失敗不會被當成空閒。
- 不終止其他人的程序；worker 啟動前會再查一次。
- 關閉終端仍會等待；如需取消，對印出的排隊 PID 執行 kill PID，程式會清理自己啟動的子程序。

這是空閒偵測，不是實驗室統一排程器，無法保留下一個時段。持續常駐的模型服務可能不會自己釋出 GPU，需與使用者協調時段。CUDA 探測子程序退出後有最多一秒的短暫重查，並不會忽略仍在執行的工作。

## 資料格式與電路規格

### accounts.json

共用範例：

```json
{
  "version": 1,
  "block_number": 123,
  "price": "2000000000",
  "maintenance_margin_bps": 500,
  "decimals": { "collateral": 6, "size": 6, "price": 6 },
  "n": 2,
  "accounts": [
    { "id": 0, "collateral": "500000000", "size": "1500000", "entry_price": "1950000000" },
    { "id": 1, "collateral": "200000000", "size": "-800000", "entry_price": "2010000000" }
  ]
}
```

- decimals 固定為 6，維持保證金 500 bps 是 circuit 的編譯時常數。
- collateral、size、entry_price、price 的大數字使用十進位字串；負 size 代表空單。
- collateral、|size|、entry_price、price 都小於 2^64；id 小於 2^16；block_number 為 uint64。
- n 是 1–65536 之間的 2 的冪；讀入後補齊到 n。
- 共用 loader 的驗證細節要留意：CUDA loaders 可依 id 整理無序／缺號資料；prover JSON loader 要求已提供的 id 從 0 連續且等於陣列位置。二進位 witness 也要求補齊後每筆 id 等於位置。跨模組最保險的共用輸入是依 id 排好、連續編號、只在尾端補零。
- Anvil snapshot 另附 position_id／owner 等 metadata，prover 會忽略；目前 root 未承諾 position_id。

### Margin 與健康條件

```text
margin_scaled = (collateral × 10^6 + size × (price − entry_price)) × 10000
                − |size| × price × 500
healthy ⇔ margin_scaled ≥ 0
```

size 帶符號；margin 剛好 0 是健康。電路對輸入和 margin 做範圍約束，並重建全部葉節點與 root；不直接相信外部傳進來的健康旗標。修改精度、範圍或公式需同步修改所有實作、test vector、key 與 verifier。

### Poseidon2、pack 與 Merkle

| 項目 | 規格 |
| --- | --- |
| Field | BN254 scalar field |
| Poseidon2 | width 2、S-box x^5、6 full rounds（3+3）、50 partial rounds |
| Constants | 使用 interfaces/zk_interface.json，不自行選 seed／重新生成另一組 |
| 外部矩陣 | M_E = [[2,1],[1,2]] |
| 內部矩陣 | M_I = [[2,1],[1,3]] |
| Compress | x = Permutation([l,r])；輸出 x[1] + r mod p |
| Leaf | Compress(pack, 0) |
| Node | Compress(left, right) |
| Padding | 零帳戶仍含 id=index，不能用雜湊 0 代替葉節點 |

```text
pack = collateral | (size_abs << 64) | (entry_price << 128)
     | (id << 192) | (is_short << 208)
```

pack 共 209 bits。Permutation 先乘 M_E，第 0–2 輪 full、第 3–52 輪 partial、第 53–55 輪 full；partial round 只對第 0 個元素套 S-box。元素對外為 32-byte 大端序；Merkle CUDA API 的 Fr 是標準形、4×uint64 little-endian limbs，跨模組時須轉換。

| 輸入 | n | Root |
| --- | --- | --- |
| interfaces/test_vectors/accounts_example.json | 2 | 0a2d94950c90112059534f47f6bb679c482f7bb074b4d740adcc7e64c7b8be99 |
| interfaces/test_vectors/accounts_example_n4.json | 4 | 12fa8073344c63786a330216250e0daecc1d6ed6ce958e646fe756a1b331ec6e |
| example.json | 1024，2 筆非零帳戶 | 2f535ee3beb80bfff451488737d36a424af3b9ceb2255fa6b802b2fe3c7f6688 |

對答案順序：permutation → compress → pack／leaf → 各層節點 → root。重新產生 interfaces/zk_interface.json 由成員 3 執行，不手動修改 round keys。

### witness.bin

本專案採 gnark v0.14.0 BN254 的輸入 witness 格式：

| 區段 | 長度 | 內容 |
| --- | --- | --- |
| 公開輸入數 | 4 bytes | uint32 big-endian，3 |
| 私有輸入數 | 4 bytes | uint32 big-endian，5N |
| 全部元素數 | 4 bytes | uint32 big-endian，3+5N |
| 公開輸入 | 96 bytes | root、price、block_number |
| 帳戶資料 | 160N bytes | 每帳戶 id、collateral、size_abs、is_short、entry_price，各 32 bytes big-endian |

檔案總大小為 12 + (3 + 5N) × 32 bytes；N=1024 時為 163,948 bytes。每個元素必須小於 scalar modulus，帳戶欄位另受 uint64／id／bool 範圍限制。

**witness.bin 不包含 solver 的全部中間結果。**CPU solver 還要算 Poseidon2 每輪、Merkle、margin 與 bit decomposition 的 wire values。GPU 帳戶序列化加速不等於完整 solver 已 GPU 化。

### Proof 與公開輸入

公開輸入固定為 root、price、block_number。block_number 的 64-bit circuit 範圍檢查不等於自動取得鏈上歷史狀態；真 runner 用固定區塊 RPC 讀取並保存 hash，合約端仍有 root 信任假設。

Pipeline proof JSON 的 format 是 gnark-v0.14-bn254-groth16-write-to-v1，含 proof_hex、public_witness_hex。這是 gnark 格式，不能直接把 proof_hex 填進 GnarkVerifierAdapter。

```bash
out/pipeline_prover export-solidity out/my-keys out/Verifier.sol
out/pipeline_prover solidity out/my-keys out/my-pipeline-run/epoch-000000.json out/calldata.json
```

轉換後是 bn254-groth16-solidity-v1，包含十進位字串 root／price／block_number、256-byte proof 與 vk_sha256。不同 proof 的位元組本來就可能不同；正確性看 verify，不要求 proof bytes 一致。

## 驗證與測試

### GPU 模組與 baseline

```bash
ctest --test-dir build --output-on-failure
ctest --test-dir build/pipeline -R '^pipeline\.' --output-on-failure
```

Merkle 測試包括 field arithmetic、permutation／compress、pack、n=2／4 每層節點、AoS／SoA、不同 builder。Baseline 會對照 scalar／OpenMP／AVX-512 IFMA 與 GPU 輸出；部分 GPU／IFMA 測試在硬體不可用時會跳過，須看測試輸出，不能把 skip 算成硬體測試通過。

### Go、EVM 與等待模式

```bash
go -C prover test ./...
go -C pipeline/prover test ./...
ZKLA_TEST_EVM=1 go -C pipeline/prover test -v ./...
python3 -m unittest discover -s onchain/tests -p 'test_gpu_wait.py' -v
```

Go loader 測試涵蓋有效輸入、header／長度錯誤、非 canonical field、欄位超限、錯 id／short flag、root 與帳戶竄改。橋接測試涵蓋 Solidity 格式、公開輸入竄改、不同 Setup key 的拒絕，以及真 verifier／adapter／registry 的 EVM 提交。ZKLA_TEST_EVM=1 需要 forge 與可離線編譯的 solc。

使用現有實際 GPU proof 做 EVM 重驗：

```bash
ZKLA_TEST_EVM=1 \
ZKLA_EVM_KEYS="$PWD/out/my-keys" \
ZKLA_EVM_PROOF="$PWD/out/anvil-e2e-w8thmcxs/compare-00-with-chain/epoch-000000.json" \
  go -C pipeline/prover test -run '^TestSolidityEVM$' -v .
```

### Pipeline 真 proof 整合測試

```bash
python3 pipeline/tests/test_e2e.py
python3 pipeline/tests/test_devices.py
python3 pipeline/tests/test_startup.py
# 下列 runtime 測試需要既有 out/keys-4：
python3 pipeline/tests/test_runtime.py
# 下列統計測試需要 NumPy／SciPy：
python3 pipeline/tests/test_statistics.py
```

E2E 測試涵蓋真 proof、serial／pipeline witness 相同、獨立 verify、竄改／不健康／錯 backend 的拒絕。即使 backend=cpu，這條測試仍需要 GPU preparation；沒有 GPU 的 shell 無法用它證明整條 pipeline 可執行。

### 合約測試

```bash
cd onchain/contracts
forge test --offline --match-contract Groth16Test -vv
cd ../..
```

既有 Groth16Test 有 11 項測試，涵蓋正常／漏報快照的真 proof、零 proof、竄改、錯 price／root／block、錯 epoch、錯長度、重放與 Gas。這是 EVM 測試；真 Anvil 提交的證據另在 runner receipts。

需要檢查 CUDA memory／race／synchronization 時，依 merkle_tree README 使用相容版本 compute-sanitizer。成員 4 也保留了修補版 backend 的 N=1024 sanitizer 紀錄，但不能宣稱它已覆蓋所有 GPU、所有 N 或所有非同步排程。

## 本專案真端到端實測結果

### A. 11/30：小型功能 demo

paslab36，1× RTX 4090、1 prover、4 Go threads、N=1024、8 個實際倉位、2 份快照：

| 指標 | 結果 |
| --- | --- |
| 真回鏈提交 | 2／2 Verified |
| GPU worker 載入／啟動 | 15.77 s |
| 暖機 | 約 0.54 s |
| 啟動加暖機 | 16.31 s |
| 兩期 pipeline 批次 | 0.857 s |
| Pipeline 吞吐量 | 2.33 epochs/s |
| 每期 prove（含 CPU solver） | 約 394–405 ms |
| 每期鏈下 verify | 約 1.3–1.5 ms |
| 完整 demo | 依檔案時間回推約 25 s，非正式總 wall-clock 計時 |
| 每筆 submitAudit 的整筆交易 Gas | 256,376 |

這個單卡單 worker demo 不能直接拿來除以成員 4 雙卡 24-worker 的速度。詳細拆解見 [11/30 報告](results/e2e/20261130_paslab36.md)。

### B. 12/1：同機雙 4090 配對比較

共同設定：paslab36、2× RTX 4090、24 個 prover、每個 2 threads、16 邏輯 CPU affinity、N=1024、8 個實際倉位、4 份快照、每 case 48 epochs、3 組配對。所有欄位為各自的中位數。

| 指標 | pipeline-only | with-chain |
| --- | --- | --- |
| GPU pipeline 核心吞吐量 | **19.54 epochs/s** | **18.62 epochs/s** |
| 48 期 pipeline wall time | 2.457 s | 2.578 s |
| Proof 轉換、提交與回鏈檢查 | — | 5.007 s |
| 48 期完整 case wall time | 2.458 s | 7.498 s |
| 完整 case 吞吐量 | 19.52 epochs/s | **6.40 epochs/s** |

各欄中位數可能來自不同組，不應直接相加。回鏈階段約 104 ms／epoch，包括 Go proof 解碼／再驗證／轉換、RPC、兩筆交易、receipt／event／state 檢查，不是純 Solidity verifier 的時間。

| 組別 | Pipeline-only 核心 | With-chain 核心 | 回鏈階段 | With-chain 整組 |
| --- | --- | --- | --- | --- |
| 1 | 2.618 s／18.34 epochs/s | 2.578 s／18.62 epochs/s | 4.918 s | 7.498 s |
| 2 | 2.384 s／20.14 epochs/s | 2.580 s／18.60 epochs/s | 5.007 s | 7.590 s |
| 3 | 2.457 s／19.54 epochs/s | 2.357 s／20.37 epochs/s | 5.104 s | 7.462 s |

驗證結果：

- 288 張計時 proof 全部通過 pipeline 的鏈下 verify。
- 144 張計時 proof 全部實際回鏈成功；144 份 receipt 成功，狀態為 Verified。
- 另有一張暖機 proof 在計時前做回鏈煙霧測試，空白 proof／重放拒絕通過。
- 每組的兩個 case 逐期 witness bytes 完全相同。
- 完成後另抽查每個 case 每組第一張 proof，共 6 張，以 CPU verifier 獨立驗證通過；不把抽查誤寫為已對全部 288 張額外獨立驗證。
- 共用 pool 啟動與暖機為 **84.59 秒**，未計入批次吞吐量。common_setup_ms 包含前面的 GPU 排隊，不能當作純初始化時間。

核心吞吐量中位數差約 4.7%，各組互有高低；3 組描述性結果不足以宣稱固定核心效能退化。完整回鏈的額外工作才是主要的整體時間差。這裡的 144 次提交重複使用 4 份快照、每次產生新 proof，不是 144 個不同市場時刻。

來源：[12/1 配對報告](results/e2e/20261201_matched_4090.md)。本機完整產物在 out/anvil-e2e-w8thmcxs/；該目錄被 Git 忽略，不能假設 clone repo 後就有原 proof／key／receipt。

## 成員 4 正式 pipeline 實驗結果

以下兩輪皆量測純鏈下 pipeline，每期 1,024 個帳戶。11/29 使用針對吞吐量調校的 prover 數，12/1 固定 proposed 的活躍 prover 總數以觀察新增一張 GPU 的效果。跨規模實驗另以每帳戶秒數報告。

### 三個配置與量測定義

| 配置 | GPU 數 | 執行方式 |
| --- | --- | --- |
| Single-GPU baseline | 1 | 1 個 prover，當期 preparation／prove／verify 完成後才處理下一期 |
| Single-GPU proposed | 1 | CUDA stream overlap、跨 epoch pipeline、同卡常駐 prover pool |
| Dual-GPU proposed | 2 | 相同方法，proving 排到兩張 GPU |

- 每個配置固定 **16 個 CPU allocation**，包括 scheduler、preparation、resident provers 與 CUDA host threads，以 affinity 檢查。
- 同一次實驗共用輸入、key、circuit、演算法及 backend safety fixes。
- Baseline 也使用相同修補，是逐期排程對照，不是未修改的舊 main，也不是成員 6 的 CPU baseline。
- 正式時間包含 I/O、host validation、solving、proving、鏈下 verify、輸出寫檔及 fill／drain。
- 排除初始化與真 proof 暖機。每個 pool 使用 parallel startup，未在 timing window 內重新載入 key。
- 同一平台內的比較控制 CPU 預算；不同平台的 CPU／driver／拓撲不同，不能藉此排名 GPU 硬體。

### N=1024 的批次吞吐量

兩個平台的三種配置均分配 16 個邏輯 CPU。每個點代表一個批次的 48 張已驗證 proof 除以該批經過秒數，柱高是 8 個配對批次的中位數。兩輪的 baseline 都由一個 prover 在一張 GPU 上逐期執行。圖中箭頭表示從單卡到雙卡時，proposed 啟用的 prover 總數。

![N=1024 鏈下吞吐量。RTX 4090 與 H100 各比較 11/29 調校配置及 12/1 固定四個 prover 的配置](pipeline/results/paired-20261201/n1024-throughput.png)

| 平台 | 實驗（單卡 → 雙卡活躍 provers） | 單卡 baseline（epochs/s） | 單卡 proposed（epochs/s） | 雙卡 proposed（epochs/s） | 雙卡／單卡 proposed（95% CI） |
| --- | --- | ---: | ---: | ---: | ---: |
| RTX 4090 | 11/29 調校（8 → 24） | 3.766 | 11.883 | 18.976 | 1.541× [1.499, 1.582] |
| RTX 4090 | 12/1 固定（4 → 4） | 3.764 | 9.855 | 11.882 | 1.211× [1.180, 1.242] |
| Nano 5 H100 | 11/29 調校（8 → 24） | 3.597 | 9.416 | 18.383 | 1.913× [1.849, 1.970] |
| Nano 5 H100 | 12/1 固定（4 → 4） | 2.774 | 8.658 | 10.652 | 1.187× [1.107, 1.266] |

最後一欄先在每組配對批次內計算雙卡／單卡吞吐量比，再對八組取幾何平均，區間來自配對 bootstrap。固定四個 prover 時，單卡啟用四個，雙卡各啟用兩個，每個 prover 四個 threads。這組配置在 RTX 4090 上增加 21.1% 吞吐量，在 H100 上增加 18.7%。兩平台各有 1,152 張計時 proof 的獨立 CPU 驗證紀錄。[12/1 RTX 4090 紀錄](pipeline/results/paired-20261201/y46/n1024/) · [12/1 H100 紀錄](pipeline/results/paired-20261201/nano5/n1024/)

12/1 的相同配對流程另完成 RTX 4090 的 [N=2,048](pipeline/results/paired-20261201/y46/n2048/) 與 [N=4,096](pipeline/results/paired-20261201/y46/n4096/)，以及 H100 的 [N=2,048](pipeline/results/paired-20261201/nano5/n2048/)。各目錄的 protocol 記錄該規模的批次長度、worker 數和每 worker 的 threads。

### 11/29 調校配置的配對加速比與 95% bootstrap CI

這些是 8 個配對 batch 的幾何平均加速比，不是上表中位數直接相除。

| 平台 | 單卡 proposed／baseline | 雙卡 proposed／單卡 proposed | 雙卡 proposed／baseline |
| --- | --- | --- | --- |
| RTX 4090 | **3.220×** [3.156, 3.300] | **1.541×** [1.499, 1.582] | **4.962×** [4.826, 5.079] |
| Nano 5 H100 | **2.627×** [2.593, 2.662] | **1.913×** [1.849, 1.970] | **5.026×** [4.909, 5.135] |

每平台三項比較的 exact paired two-sided p=0.0078125，Holm 調整後 p=0.0234375；依預先聲明的分析皆顯著。Bootstrap 50,000 次，CI 是個別區間，不是同時信賴區間；實驗單位是完整 batch pair，不是每個 epoch。

### 11/29 調校配置的參數

| 項目 | RTX 與 H100 正式設定 |
| --- | --- |
| 電路大小 | N=1024 |
| 輸入 | 4 份相同來源的完整合成快照 |
| 每 case 每組 epochs | 48 |
| 隨機配對組數／seed | 8／20261129 |
| CPU allocation | 16，所有配置相同 |
| Baseline prover | 1 個、逐期完成 |
| 單卡 proposed 活躍 prover | 第 1 張 GPU 上 8 個 |
| 雙卡 proposed 活躍 prover | 每 GPU 12 個，共 24 個 |
| 每 proposed worker Go／solver threads | 2，共享相同 16 CPU allocation，不代表有 48 個獨佔 CPU |
| Queue depth | 48 |
| Runtime warmup | 24 張真 proof |
| Launch／host wait | async／sleep |
| 初始化 | parallel，排除於計時 |

Proposed 配置從同一 resident pool 選取活躍 workers；未選中的 workers 仍持有 key，但不產生 proof。GPU 數增加時也調整 worker pool，因此 scaling 數字包含排程配置的影響。

### 11/29 調校配置的驗證與穩定性

| 平台 | 計時 proof 的額外獨立 CPU 驗證 |
| --- | ---: |
| RTX 4090 | 1,152／1,152 通過 |
| H100 | 1,152／1,152 通過 |
| 合計 | **2,304／2,304 通過** |

另外檢查 witness bytes、key hashes、CPU affinity、活躍 worker 數和統計。Protocol、每組逐期時間、startup、telemetry、統計及離線驗證 manifest 均保存在原結果目錄。

| 吞吐量穩定性 | RTX 4090 | H100 |
| --- | ---: | ---: |
| Baseline 變異係數 | 0.37% | 0.34% |
| 單卡 proposed 變異係數 | 3.14% | 2.10% |
| 雙卡 proposed 變異係數 | 3.86% | 3.00% |
| 雙卡後半／前半吞吐量比 | 1.054 | 0.983 |

RTX 雙卡在後半段提高約 5.42%，略超描述性穩定容忍值 5%；其他 RTX 配置與全部 H100 配置通過該描述性檢查。顯著加速不等於跨天恆定吞吐量。

H100 的雙卡 scaling 1.913× 達到預先定義的 near-double 目標（點估計至少 1.8、CI 下界大於 1）；RTX 的 1.541× 未達這個門檻。

整個比較實驗的初始化與暖機成本：RTX 共 101.83 s，H100 共 148.74 s，是 baseline runtime 加 shared proposed pool 的總和，不是每個配置的獨立 cold-start。常駐 keys 消耗 RAM／VRAM，排隊也會增加單期 latency；此方法主要改善持續吞吐量。

先前 RTX 1.80× scaling 是 256 epochs／batch、沒有 matched sequential baseline 的舊實驗，未併入本節 48-epoch 實驗。舊資料仍保留供追溯，不能混成同一張正式表。

### 11/29 原始紀錄

八個批次的執行順序與吞吐量趨勢見 [RTX 4090 逐批圖](pipeline/results/baseline-20261129/y46/three-way.png) 和 [H100 逐批圖](pipeline/results/baseline-20261129/nano5/three-way.png)。

- [RTX protocol](pipeline/results/baseline-20261129/y46/protocol.json)、[statistics](pipeline/results/baseline-20261129/y46/statistics.json)、[offline validation](pipeline/results/baseline-20261129/y46/offline-validation.json)。
- [H100 protocol](pipeline/results/baseline-20261129/nano5/protocol.json)、[statistics](pipeline/results/baseline-20261129/nano5/statistics.json)、[offline validation](pipeline/results/baseline-20261129/nano5/offline-validation.json)。
- [實驗備份 checksum](pipeline/results/baseline-20261129/archives.json)：完整 proof／witness archives 保留在忽略的本機 out/，不全部放 Git。
- 11/29 目錄隔離驗證另涵蓋 36 張 CPU proofs、8 張 GPU proofs 的獨立 CPU verify、circuit 一致性，以及 2,210 個搬移的非 Markdown 檔內容不變；見 [validation.json](pipeline/results/isolation-20261129/validation.json)。
- Sanitizer 證據是本地 N=1024 的一個 warmup 加八個 timed proofs、零 memcheck 錯誤，不是兩個遠端平台的全面 sanitizer 測試。

### 重跑 11/29 調校配置的三組比較

先依前文建好 binary、輸入與 key。工具會使用可見裝置內的 ordinal 0、1；CUDA_VISIBLE_DEVICES 的 0,2 是原 paslab46 配置，只有兩張卡的 paslab36 改為 0,1。

```bash
CUDA_VISIBLE_DEVICES=0,1 python3 pipeline/scripts/three_way.py out/my-epochs/*.json \
  --keys out/my-keys --out out/my-three-way --trials 8 --epochs 48 --seed 20261129 \
  --single-provers 8 --dual-provers-per-gpu 12 --gpu-safety async --queue-depth 48 \
  --timeout 120 --cuda-wait sleep --cpu-policy shared --worker-threads 2 --shared-pool
python3 pipeline/scripts/verify_three_way.py out/my-three-way --keys out/my-keys
```

有固定 matplotlib 依賴後才執行：

```bash
python3 pipeline/scripts/plot_three_way.py out/my-three-way --title 'RTX 4090: three-way comparison'
```

Nano 5 使用 [nano5_three_way.sbatch](pipeline/scripts/nano5_three_way.sbatch)，預期 out/epochs-1024/、out/keys-1024/ 與已建好的工具鏈，透過 Slurm、2 GPUs、16 CPUs 執行。先檢查可用額度與約定預算，再提交；不要在 login node 跑 GPU 工作，不使用 salloc 或自動重試。

已完成的 job 507537 使用 328 秒、9.1111 SU，單次 allocation、無重試。原腳本上限 6 分鐘、最多 10 SU。wallet 當時不可用；舊紀錄的剩餘額度估計不是目前官方餘額，不應直接拿來決定新提交。

### 12/1 跨規模實驗（每帳戶秒數）

這組跨規模量測的批次配置為每張 GPU 一個 prover。在 N=1,024，每批 4 個 epochs，依每帳戶批次秒數換算的單卡／雙卡吞吐量為 RTX 4090 的 3.81／6.11 epochs/s、H100 的 3.67／6.86 epochs/s。每個 epoch 稽核一份含 N 個帳戶的快照。CPU 與單卡 GPU 欄以暖機後的單期鏈下稽核時間除以 N，涵蓋前處理、proving、驗證和 proof 寫檔。雙卡欄以整批完成時間除以該批的帳戶總數（N × 已驗證 epochs），表示持續處理時每個帳戶分攤的秒數。各欄取量測批次的中位數，數值越低越快。

| 每期帳戶 N | RTX 平台 CPU（s/帳戶） | RTX 4090 單卡（s/帳戶） | RTX 4090 雙卡批次（s/帳戶） | Nano 5 CPU（s/帳戶） | H100 單卡（s/帳戶） | H100 雙卡批次（s/帳戶） |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,024 | 0.0010187 | 0.0002977 | 0.0001599 | 0.0013566 | 0.0002676 | 0.0001425 |
| 2,048 | 0.0009473 | 0.0002334 | 0.0001278 | 0.0012766 | 0.0002425 | 0.0001248 |
| 4,096 | 0.0008959 | 0.0002479 | 0.0001343 | 0.0011852 | 0.0002419 | 0.0001164 |
| 8,192 | 0.0008781 | 0.0002195 | 0.0001315 | 0.0010726 | 0.0002048 | 0.0001129 |
| 16,384 | 0.0009312 | 0.0006378 | 0.0003152 | 0.0010858 | 0.0002108 | 0.0001247 |
| 32,768 | 0.0008812 | 0.0006465 | 0.0004373 | 0.0011635 | 0.0002616 | 0.0001137 |
| 65,536 | 0.0008849 | 0.0006571 | 0.0004442 | 0.0011798 | 0.0002647 | 0.0001514 |

在 N=65,536 時，RTX 平台的 CPU 與單卡 GPU 分別耗時 **58.00 s 與 43.06 s（1.35×）**，Nano 5 分別為 **77.32 s 與 17.35 s（4.46×）**。這一列的單期 CPU 與 GPU 各量到一張 proof，加速比描述該次觀測。各規模的批次數、每批 proof 數與雙卡／單卡批次吞吐量比收錄於[每帳戶實測表](pipeline/results/evaluation-20261201/per-account.csv)。

- Merkle 和 witness 各自有 kernel 計時、含傳輸計時及 16 執行緒 CPU 對照。[Kernel 實測](pipeline/results/evaluation-20261201/kernels.csv) · [H100 硬體計數器](pipeline/results/evaluation-20261201/roofline.csv) · [RTX 4090 硬體計數器](pipeline/results/evaluation-20261201/rtx-roofline.csv)
- 每期計時可拆到前處理、載入、proving、驗證與寫檔。另有逐項停用優化的量測、MSM window 掃描和本機鏈上交易的 gas 紀錄。[分階段計時](pipeline/results/evaluation-20261201/audit-stages.csv) · [優化比較](pipeline/results/evaluation-20261201/audit-ablation.csv) · [MSM 掃描](pipeline/results/evaluation-20261201/msm-windows.csv) · [交易收據](pipeline/results/evaluation-20261201/chain-receipts.csv)
- 兩台平台合計封存 459 張 proof，已逐張用對應規模的驗證金鑰在 CPU 重驗通過。另在 N=65,536 實測單一 H100 prover 的常駐 proving-key 群元素占用 **17.99 GB** 顯存。[Proof 清單](pipeline/results/evaluation-20261201/verification/manifest.csv) · [H100 顯存量測](pipeline/results/key-vram-20261202/measurement.json)

## 其他模組結果與 Gas

### Prover 早期開發結果

來源：[prover/README.md](prover/README.md)，paslab36 RTX 4090。這是開發期的單次 CPU／GPU proving 比較，不是上面的 24-prover batch 實驗，也不是正式中位數結果。

| N | Constraints | CPU prove | GPU prove | 初步加速比 |
| --- | ---: | ---: | ---: | ---: |
| 1024 | 750,537 | 0.65 s | 0.29 s | 2.2× |
| 2048 | 1,501,129 | 1.22 s | 0.46 s | 2.7× |
| 4096 | 3,002,313 | 2.26 s | 0.98 s | 2.3× |
| 8192 | 6,004,681 | 4.38 s | 1.36 s | 3.2× |

一組 N=8192 的另一筆拆解顯示 solver 約 0.80 s、GPU prove 合計約 1.25 s，solver 佔約 64%。那一組不應與表中不同次的 1.36 s 混算。畫面的 per_account=732 是整數除法捨去小數；N=1024 的實際平均約 733 constraints／帳戶，不是每筆恰好 732 條。

### Merkle 與 CPU baseline

成員 1 的 naive／CUDA Graph／fused／fused_strided 與 AoS／SoA ablation 在 [merkle_tree README](merkle_tree/README.md)；成員 6 的 scalar／OpenMP／AVX-512 IFMA 在 [baseline README](baseline/README.md)。

12/2 在 paslab57（Xeon w9-3475X）完成三輪 CPU 量測。在 N=65,536，36 threads 的 AVX-512 IFMA Merkle 為 3.129 ms，OpenMP witness 為 0.0294 ms，兩者均取三輪中位數。H100 的 Nsight Compute 紀錄另提供 GPU 整數指令率、DRAM 流量及 register-cap 比較。[CPU 實測與方法](baseline/README.md#results-on-a1-for-the-paper) · [H100 profiling](results/ncu/nano5_H100_510920/) · [Register-cap 實驗](results/merkle_regcap/)

### 鏈上 Gas

下表採用 Anvil 真交易收據。執行 Gas 為收據的 gasUsed 扣除 21,000 基本交易費與 calldata gas。[逐項原始紀錄](onchain/results/gas_ops.csv)

| 操作 | 整筆交易 Gas | 執行 Gas |
| --- | ---: | ---: |
| gnark Verifier.verifyProof | 227,566 | 201,578 |
| commitSnapshot | 137,092 | 115,060 |
| AuditRegistry.submitAudit（含驗證） | 256,376 | 230,796 |

下表為 Foundry 對不同帳戶數量測的 scanAll 執行 Gas。[掃描紀錄](onchain/results/gas_scan.csv)

| scanAll 帳戶數 | 執行 Gas |
| --- | ---: |
| 16 | 125,537 |
| 256 | 1,845,824 |
| 1024 | 7,347,546 |
| 4096 | 29,376,049 |
| 16384 | 117,472,114 |
| 65536 | 469,869,998 |

全掃描 Gas 隨 N 成長；Groth16 驗證在固定 proof scheme／公開輸入數下不隨帳戶數線性增加。12/1 的七種規模都已將 proof 提交到本機 Anvil 並取得 Verified 收據。N=65,536 的 commit 與 submit 分別耗用 137,084 與 256,348 gas，合計 393,432 gas。[逐規模交易收據](pipeline/results/evaluation-20261201/chain-receipts.csv)

大規模 scanAll 的測試提高了 gas limit；真實鏈上不代表能在一筆交易或一個區塊放入同樣工作。

## 如何正確解讀效能

| 指標 | 算什麼 | 不代表什麼 |
| --- | --- | --- |
| GPU kernel ms | GPU 上特定 kernel 的執行 | 不含全部讀檔、傳輸、CPU solver、驗證 |
| prove_ms | gnark Prove 呼叫，包含 CPU solving 和 GPU 工作 | 不是純 GPU 運算時間 |
| Pipeline epochs/s | 批次完成且 verify 成功的 epochs／wall time | 不含 Anvil，通常也排除 setup／warmup |
| 單期 latency | epoch 被接納到完成，包含排隊 | 不能直接當成 throughput 的倒數 |
| With-chain total | batch 加轉換、真交易及狀態核對 | 不是單純 prover 的速度 |
| Startup／warmup | key 載入、context、初始化與真 proof 暖機 | 不能忽略後又拿 cold-start demo 相比 |
| Gas | EVM 工作量指標 | 不是本地毫秒，也不是公鏈確定性確認時間 |

11/29 調校配置的雙 4090 是 18.976 epochs/s；本次回鏈 case 的 pipeline 部分 18.619，數值差約 1.9%。但機器（paslab46／paslab36）、帳戶內容及組數不同，只能作背景參考；真正同機配對是 19.539 對 18.619，且只有 3 組，不能宣稱顯著退化。

不要把單 GPU／1 prover／2 epochs 的 2.33 epochs/s 和雙 GPU／24 provers／48 epochs 的 18.976 直接相除。也不要把完整 demo 約 25 秒和暖機後的 48 期批次約 2.5 秒當成同一範圍。

## 常見問題與排查

| 現象 | 原因／處理 |
| --- | --- |
| go 指到 1.18 等舊版 | 正確 Go bin 放到 PATH 前面，再 go version；env.sh 不會覆蓋已存在的 go |
| 找不到 nvcc | 設定正確 CUDA_HOME／PATH，再 source env.sh；不要把 driver 顯示的 CUDA 上限當成 toolkit 版本 |
| ICICLE library 找不到／backend load 失敗 | 確認 ICI_PREFIX、ICICLE_BACKEND_INSTALL_DIR、LD_LIBRARY_PATH 和相同版本的 library；source pipeline/prover/env_icicle.sh |
| 配對測試說 selected GPUs have active compute processes | 看列出的 PID／使用者／gpu-busy.json；等卡空閒或使用 queue_compare.sh，不直接終止他人程序 |
| 等很久仍不開始 | 常駐模型服務可能不會自動結束，查看 gpu-wait.json 與 log，協調使用時段 |
| n 與 key 不符 | 換對應 key set，或在新目錄重新 Setup；同時匯出對應 verifier |
| pairing does not match | 檢查 key／circuit／公開輸入／proof 格式；相同 n 不表示同一組 Setup |
| proof 格式正確但 root 為 0 | 手動 gen_witness 沒給 root 時會留零；用 Merkle 結果或完整 pipeline 填入，不可亂補 |
| Circuit 對不健康帳戶 prove FAILED | 這是預期拒絕；健康條件是所有 margin 非負，不能提交一張聲稱全部健康的有效 proof |
| 舊 standalone prover 連續 prove illegal memory access | 先分辨是否用了修補版 pipeline backend；原版可用 blocking 做診斷，但不得把其效能當成 patched async 結果 |
| prepare worker exited／nvidia-smi driver error | 先確認目前 shell 有 GPU／driver 存取權限；受限工具 shell 不一定等於主機終端 |
| forge build --offline 找不到 compiler | 先在可連網環境完成相容 solc 安裝／forge build，再跑離線 E2E |
| 只看到 pipeline verified=true | 這是鏈下驗證；回鏈成功要看 receipt／AuditVerified／registry Verified |
| out/ 沒有歷史結果或 key | 這些產物不進 Git；重建／重新 Setup，或向保存者取得相符的一整組產物 |
| 結果目錄已存在 | 選新目錄，避免舊檔造成假成功；不要直接覆蓋正式原始資料 |

查 GPU 佔用只需讀取，不必停止程序：

```bash
nvidia-smi --query-compute-apps=gpu_uuid,pid,process_name,used_gpu_memory --format=csv
```

若要查特定程序的擁有者，使用實際查到的 PID：ps -o user,pid,ppid,etime,comm -p PID1,PID2。這裡不列歷史使用者／PID 當成永遠有效的狀態。

## 安全模型與限制

1. **承諾內完整性和真實市場完整性不同。**Circuit 檢查 root 對應的帳戶集合全部健康，但合約不自行驗證 sequencer 提交的 root 是否包含所有市場帳戶。惡意或錯誤的快照來源仍可能漏帳戶，這需要額外的可信狀態承諾設計。
2. **block_number 範圍檢查不是鏈上狀態證明。**Runner 固定區塊 RPC 讀取、核對區塊 hash 是目前的整合方式，不能取代對不可信 sequencer 的協定保證。
3. **position_id 未被 root 承諾。**Snapshot 中的 id 是重新連續編號的位置；鏈上 position_id 是 metadata，後續狀態承諾設計要處理這層對應。
4. **這次真 E2E 是健康快照路徑。**長時間 keeper、崩盤、漏清算模擬的舊腳本仍使用 MockVerifier；其結果不能稱為同一套真 GPU 回鏈結果。
5. **帳戶數與快照來源。**從真實開倉、RPC 讀取快照到回鏈的 demo 使用容量 N=1,024、8 個實際倉位。以合成快照完成鏈下 proving 並將 proof 提交本機 Anvil 的實測涵蓋 N=1,024 至 65,536。
6. **CPU solver 仍存在。**帳戶 witness kernel 不會自動消除 gnark 的中間 wire 求解成本。
7. **Setup 是實驗流程。**這裡使用的 key 產生方式供研究與 Demo，沒有完成生產用途的可信設定 ceremony 或完整部署安全審查。
8. **Anvil 是本地鏈。**MockUSDC／MockOracle 是測試元件，沒有正式資產或真實預言機；本地確認速度不能代表公開網路。
9. **失敗／未提交不自動證明 keeper 有罪。**deadline、資料可用性、prover 故障與可歸責性需在安全模型中另外定義。
10. **吞吐量不等於低延遲。**Resident pool 與排隊改善總處理量，但增加 RAM／VRAM 和某些 epoch 的等待；大量新 key 載入仍有數十秒成本。

## 重現資料與 Git 協作

### 保留什麼

正式數據至少保存：Git commit／未提交 patch、硬體／driver／toolchain、編譯 flags、輸入 hash、circuit／pk／vk hash、每組設定與順序、所有成功／失敗、原始 CSV／JSON／log、proof／witness 的保存位置，以及驗證 manifest。

```bash
mkdir -p out/env-records
bash tools/record_env.sh out/env-records/current-machine.txt
```

Go module cache、CMake cache、二進位檔、key 與結果目錄是不同東西。共享 source 不代表其他人取得你本機 out/ 裡的 key；重新 Setup 後要讓 prover／verifier／proof 一起對齊。

### 協作規則

- 各模組放獨立目錄，例如 witness/、prover/、pipeline/。
- 在 feature/<module> 分支工作，推分支並開 PR，檢查與測試後再合併 main。
- merge 到 main 表示 source 合併，不自動代表 GPU／鏈上整條 E2E 已重測成功。
- 修改 interfaces/、Poseidon2 constants、帳戶編碼、margin、公開輸入或 binary 格式，先通知所有使用者並更新 test vector。
- pipeline 目前保留成員 3 circuit 的副本，以 TestMember3CircuitUnchanged 偵測 drift；onchain/gnark/ 的舊工具也有副本，修改時要一起檢查。
- 大型 key、binary、敏感檔案與完整 out/ 不直接提交；正式結果中的小型 protocol／CSV／統計／環境紀錄可依組員規則保留。

## 後續工作

- 設計 root 與完整市場狀態的可信綁定，避免只保證 sequencer 自選集合健康。
- 將長時間 keeper／價格變動／清算延遲情境接到真 GPU proof 回鏈流程。
- 讓 circuit 定義更容易共用，減少多個 Go module 的副本漂移。
- 以更多實際鏈上倉位重測從 RPC 讀取到回鏈的完整耗時，並量測各階段的峰值記憶體。
- 以固定 protocol 增加真回鏈重複組數；目前 3 組結果只作描述性觀察。
- 測試 proof 產生與轉換／提交的流水線，分析目前逐張回鏈約 104 ms／epoch 的成本。
- 以現有 [MSM window 實測](pipeline/results/evaluation-20261201/msm-windows.csv) 為基礎，增加大規模重複次數並評估將 gnark solver 搬到 GPU 的收益。

本文件提供專案入口；介面以 interfaces/zk_interface.json、命令行行為以對應程式、量測結論以各次 protocol／原始數據為準。歷史開發數字、正式 pipeline 比較與真回鏈 demo 都保留各自的適用範圍。
