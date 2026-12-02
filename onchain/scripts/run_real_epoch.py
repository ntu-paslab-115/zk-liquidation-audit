#!/usr/bin/env python3
"""Fresh Anvil -> pinned on-chain snapshots -> GPU pipeline -> real submitAudit.

Uses unlocked accounts on a new localhost Anvil owned by this process. Never
connects to a public chain, never overwrites the committed verifier or fixtures.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]


def dump(path, value):
    Path(path).write_text(json.dumps(value, indent=2) + '\n')


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024*1024), b''):
            digest.update(block)
    return digest.hexdigest()


def tool(name):
    candidates = [shutil.which(name), Path.home()/'.foundry/bin'/name]
    if name == 'go':
        candidates = [Path.home()/'go-sdk/go/bin/go', ROOT/'.go/bin/go', shutil.which(name)]
    for p in candidates:
        if p and Path(p).is_file() and os.access(p, os.X_OK):
            return str(Path(p).resolve())
    raise RuntimeError(f'{name} not found; install it or add it to PATH')


def command(args, *, cwd=ROOT, env=None, log=None, timeout=600):
    # Terminate resident pipeline workers too if a command times out.
    with subprocess.Popen(list(map(str, args)), cwd=cwd, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, start_new_session=True) as p:
        try:
            stdout, stderr = p.communicate(timeout=timeout)
        except BaseException:
            try:
                os.killpg(p.pid, signal.SIGTERM)
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
            except ProcessLookupError:
                pass
            raise
    if log:
        Path(log).write_text(stdout + stderr)
    if p.returncode:
        raise RuntimeError(f'command failed: {args[0]} (exit {p.returncode})\n'
                           + (stdout + stderr)[-4000:])
    return stdout.strip()


class RPCError(RuntimeError):
    pass


class Chain:
    def __init__(self, url, cast):
        self.url, self.cast = url, cast
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.counter = 0
        self.selectors = {}

    def rpc(self, method, params=None):
        self.counter += 1
        body = json.dumps(dict(jsonrpc='2.0', id=self.counter, method=method,
                               params=[] if params is None else params)).encode()
        request = urllib.request.Request(self.url, body, {'Content-Type': 'application/json'})
        with self.opener.open(request, timeout=120) as response:
            result = json.load(response)
        if 'error' in result:
            raise RPCError(json.dumps(result['error']))
        return result['result']

    def calldata(self, signature, *args):
        return command([self.cast, 'calldata', signature, *map(str, args)])

    def words(self, address, signature, *args, block='latest'):
        data = self.rpc('eth_call', [dict(to=address, data=self.calldata(signature, *args)), block])
        raw = data.removeprefix('0x')
        if not raw or len(raw) % 64:
            raise RuntimeError(f'invalid ABI result for {signature}: {data}')
        return [int(raw[i:i+64], 16) for i in range(0, len(raw), 64)]

    def send(self, sender, address=None, data='0x'):
        tx = {'from': sender, 'data': data, 'gas': hex(15_000_000)}
        if address:
            tx['to'] = address
        tx_hash = self.rpc('eth_sendTransaction', [tx])
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            receipt = self.rpc('eth_getTransactionReceipt', [tx_hash])
            if receipt:
                if int(receipt['status'], 16) != 1:
                    raise RuntimeError(f'transaction reverted: {tx_hash}')
                return receipt
            time.sleep(.05)
        raise RuntimeError(f'transaction not mined: {tx_hash}')

    def transact(self, sender, address, signature, *args):
        return self.send(sender, address, self.calldata(signature, *args))

    def expect_revert(self, sender, address, signature, args, error_signature):
        selector = command([self.cast, 'keccak', error_signature])[:10].lower()
        tx = dict(to=address, data=self.calldata(signature, *args), gas=hex(1_000_000))
        tx['from'] = sender
        try:
            self.rpc('eth_call', [tx, 'latest'])
        except RPCError as error:
            if selector not in str(error).lower():
                raise RuntimeError(f'expected {error_signature}, got {error}') from error
            return
        raise RuntimeError(f'{error_signature} was not raised')


def compile_contracts(run, prover, keys, forge, env):
    contracts = run/'contracts'
    (contracts/'src').mkdir(parents=True)
    for name in ['MockOracle.sol', 'MockUSDC.sol', 'PerpMarket.sol',
                 'IVerifier.sol', 'GnarkVerifierAdapter.sol', 'AuditRegistry.sol']:
        shutil.copy2(ROOT/'onchain/contracts/src'/name, contracts/'src'/name)
    command([prover, 'export-solidity', keys, contracts/'src/Verifier.sol'], env=env,
            log=run/'export-verifier.log')
    (contracts/'foundry.toml').write_text(
        '[profile.default]\nsrc = "src"\nout = "out"\nlibs = []\n')
    command([forge, 'build', '--offline'], cwd=contracts, env=env, log=run/'forge-build.log')
    return contracts


def deploy(chain, sender, contracts, name, *args):
    artifact = json.loads((contracts/'out'/f'{name}.sol'/f'{name}.json').read_text())
    code = artifact['bytecode']['object']
    encoded = ''.join(f'{int(a, 16) if isinstance(a, str) else a:064x}' for a in args)
    receipt = chain.send(sender, data='0x' + code.removeprefix('0x') + encoded)
    return receipt['contractAddress'], receipt


def snapshot(chain, addresses, n, path):
    block = chain.rpc('eth_getBlockByNumber', ['latest', False])
    tag = block['number']
    price = chain.words(addresses['oracle'], 'price()', block=tag)[0]
    length = chain.words(addresses['market'], 'positionsLength()', block=tag)[0]
    accounts = []
    for pid in range(length):
        owner, collateral, size, entry, is_long, is_open = chain.words(
            addresses['market'], 'getPosition(uint256)', pid, block=tag)
        if is_open:
            accounts.append(dict(id=len(accounts), position_id=pid,
                                 owner=f'0x{owner:040x}', collateral=str(collateral),
                                 size=str(size if is_long else -size), entry_price=str(entry)))
    if len(accounts) > n:
        raise RuntimeError('snapshot exceeds circuit capacity')
    data = dict(version=1, block_number=int(tag, 16), price=str(price),
                maintenance_margin_bps=500, decimals=dict(collateral=6, size=6, price=6),
                n=n, accounts=accounts)
    dump(path, data)
    dump(path.with_suffix('.block.json'), dict(number=data['block_number'], hash=block['hash']))
    return data


def submit_proofs(chain, addresses, sequencer, auditor, snapshots, prover, keys,
                  key_hashes, pipeline_dir, output, env, count, *, epoch_base=1,
                  negative_checks=True, verbose=True):
    """Submit this batch's fresh proofs; no proof regeneration or caching here."""
    receipts = []
    event = command([chain.cast, 'keccak', 'AuditVerified(uint256,address)']).lower()
    for i in range(count):
        path, data = snapshots[i % len(snapshots)]
        calldata_path = output/f'calldata-{i:04d}.json'
        command([prover, 'solidity', keys, pipeline_dir/f'epoch-{i:06d}.json', calldata_path],
                env=env, log=output/f'convert-{i:04d}.log')
        artifact = json.loads(calldata_path.read_text())
        if (int(artifact['price']) != int(data['price']) or
            int(artifact['block_number']) != data['block_number'] or
            artifact['vk_sha256'] != key_hashes['vk.bin']):
            raise RuntimeError('proof public inputs/key differ from exported snapshot/setup')
        block = json.loads(path.with_suffix('.block.json').read_text())
        if chain.rpc('eth_getBlockByNumber', [hex(block['number']), False])['hash'] != block['hash']:
            raise RuntimeError('snapshot block changed')
        epoch = epoch_base+i
        root, price, number = map(int, [artifact['root'], artifact['price'], artifact['block_number']])
        commit = chain.transact(sequencer, addresses['registry'],
                                'commitSnapshot(uint256,uint256,uint256,uint256)', epoch, root, price, number)
        if negative_checks:
            chain.expect_revert(auditor, addresses['registry'], 'submitAudit(uint256,bytes)',
                                [epoch, '0x'+'00'*256], 'InvalidProof(uint256)')
        submitted = chain.transact(auditor, addresses['registry'], 'submitAudit(uint256,bytes)',
                                   epoch, artifact['proof'])
        state = chain.words(addresses['registry'], 'snapshots(uint256)', epoch)
        if state[:3] != [root, price, number] or state[-1] != 2:
            raise RuntimeError(f'epoch {epoch} was not marked Verified with the expected snapshot')
        if not any(log['address'].lower() == addresses['registry'].lower()
                   and log['topics'][0].lower() == event
                   and int(log['topics'][1], 16) == epoch for log in submitted['logs']):
            raise RuntimeError('successful receipt missing AuditVerified event')
        if negative_checks:
            chain.expect_revert(auditor, addresses['registry'], 'submitAudit(uint256,bytes)',
                                [epoch, artifact['proof']], 'NotCommitted(uint256)')
        receipt = dict(epoch=epoch, status='Verified', root=str(root), price=str(price),
                       block_number=number, commit=commit, submit=submitted,
                       invalid_proof_rejected=True if negative_checks else None,
                       replay_rejected=True if negative_checks else None)
        dump(output/f'receipt-{i:04d}.json', receipt)
        receipts.append(receipt)
        if verbose:
            print(f'  epoch {epoch}: Verified; tx={submitted["transactionHash"]}; '
                  f'gas={int(submitted["gasUsed"], 16)}', flush=True)
    return receipts


def run(args, output):
    started = time.perf_counter()
    if args.n < 1 or args.n > 65536 or args.n & (args.n-1):
        raise RuntimeError('--n must be a power of two, at most 65536')
    if not 1 <= args.accounts <= args.n or not 1 <= args.epochs <= 512:
        raise RuntimeError('require 1 <= accounts <= n and 1 <= epochs <= 512')
    snapshot_count = args.snapshot_count or (min(4, args.epochs) if args.compare else args.epochs)
    if not 1 <= snapshot_count <= 32:
        raise RuntimeError('--snapshot-count must be in 1..32')
    if min(args.provers_per_gpu, args.prover_threads, args.queue_depth, args.warmup) < 1:
        raise RuntimeError('worker, thread, queue and warmup settings must be positive')
    if args.compare:
        if args.backend != 'gpu' or len(args.gpus.split(',')) != 2:
            raise RuntimeError('--compare requires --backend gpu and exactly two --gpus (e.g. 0,1)')
        if not 3 <= args.trials <= 8:
            raise RuntimeError('--trials must be in 3..8')
        cpus = sorted(os.sched_getaffinity(0))
        if not 1 <= args.cpu_budget <= len(cpus):
            raise RuntimeError('requested CPU budget is not available')
        os.sched_setaffinity(0, cpus[:args.cpu_budget])
    env = os.environ.copy()
    go, forge, cast, anvil = map(tool, ['go', 'forge', 'cast', 'anvil'])
    env['PATH'] = str(Path(go).parent) + os.pathsep + env.get('PATH', '')
    env.setdefault('GOCACHE', str(ROOT/'out/e2e-go-cache'))
    # Both supported backends still use GPU Merkle/witness preparation.
    command(['nvidia-smi', '-L'], env=env, log=output/'gpu-preflight.log')
    comparison_preflight = None
    if args.compare:
        # Check before spending time deploying/opening positions. Recheck just
        # before worker startup in case another job arrived during setup.
        from compare_pipeline import gpu_preflight
        comparison_preflight = gpu_preflight(args, output)
    go_version = command([go, 'version'], env=env)
    print(f'[1/7] Tools ready: {go_version}; backend={args.backend}', flush=True)
    prover = ROOT/'out/pipeline_prover'
    command([go, 'build', '-o', prover, '.'], cwd=ROOT/'pipeline/prover', env=env,
            log=output/'build-prover.log')
    worker = ROOT/args.prover if args.prover else (
        ROOT/'out/pipeline_prover_gpu' if args.backend == 'gpu' else prover)
    prepare = (ROOT/args.prepare).resolve()
    for binary in [worker, prepare]:
        if not binary.is_file() or not os.access(binary, os.X_OK):
            raise RuntimeError(f'{binary} missing; follow the build instructions in the top-level README.md')
    prefix = (ROOT/args.icicle_prefix).resolve()
    if args.backend == 'gpu' and not (prefix/'lib/backend').is_dir():
        raise RuntimeError(f'patched ICICLE backend missing: {prefix}; run pipeline/scripts/build_prover.sh gpu')
    env['ICI_PREFIX'] = str(prefix)
    env['ICICLE_BACKEND_INSTALL_DIR'] = str(prefix/'lib/backend')
    cuda = Path(env.get('CUDA_HOME', '/usr/local/cuda'))
    env['LD_LIBRARY_PATH'] = os.pathsep.join(
        [str(prefix/'lib'), str(cuda/'lib64'), env.get('LD_LIBRARY_PATH', '')])

    keys = (ROOT/args.keys).resolve() if args.keys else output/'keys'
    if not args.keys:
        command([prover, 'setup', args.n, keys], env=env, log=output/'setup.log')
    for name in ['n.txt', 'circuit.bin', 'pk.bin', 'vk.bin']:
        if not (keys/name).is_file():
            raise RuntimeError(f'missing pipeline key: {keys/name}')
    if int((keys/'n.txt').read_text()) != args.n:
        raise RuntimeError('--n does not match selected key set')
    key_hashes = {p: sha256_file(keys/p)
                  for p in ['circuit.bin', 'pk.bin', 'vk.bin']}
    print('[2/7] Export verifier from the exact pipeline key; compile isolated contracts', flush=True)
    contracts = compile_contracts(output, prover, keys, forge, env)
    # Reserve a free localhost port; never reuse or stop a user's existing Anvil.
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', args.port))
        port = sock.getsockname()[1]
    chain = Chain(f'http://127.0.0.1:{port}', cast)
    log = (output/'anvil.log').open('w')
    process = subprocess.Popen([anvil, '--host', '127.0.0.1', '--port', str(port),
                                '--chain-id', '31337', '--accounts', str(max(10, args.accounts+3)),
                                '--balance', '10000', '--gas-limit', '100000000', '--silent'],
                               stdout=log, stderr=log, env=env)
    try:
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError('Anvil exited: ' + (output/'anvil.log').read_text())
            try:
                if int(chain.rpc('eth_chainId'), 16) == 31337:
                    break
            except (OSError, urllib.error.URLError):
                pass
            time.sleep(.1)
        else:
            raise RuntimeError('Anvil startup timed out')
        senders = chain.rpc('eth_accounts')
        admin, sequencer, auditor = senders[:3]
        addresses, deployments = {}, {}
        def put(key, name, *constructor):
            addresses[key], deployments[key] = deploy(chain, admin, contracts, name, *constructor)
        print('[3/7] Deploy real Verifier -> GnarkVerifierAdapter -> AuditRegistry', flush=True)
        put('oracle', 'MockOracle', 2000_000000)
        put('usdc', 'MockUSDC')
        put('market', 'PerpMarket', addresses['oracle'], addresses['usdc'], 500, 1000)
        put('verifier', 'Verifier')
        put('adapter', 'GnarkVerifierAdapter', addresses['verifier'])
        put('registry', 'AuditRegistry', addresses['adapter'], sequencer, 100)
        dump(output/'deployment.json', dict(rpc=chain.url, addresses=addresses, receipts=deployments))
        print(f'[4/7] Open {args.accounts} real positions, export {snapshot_count} pinned-block snapshots', flush=True)
        for i, user in enumerate(senders[3:3+args.accounts]):
            collateral = (500+i)*1_000000
            chain.transact(admin, addresses['usdc'], 'mint(address,uint256)', user, collateral)
            chain.transact(user, addresses['usdc'], 'approve(address,uint256)', addresses['market'], collateral)
            chain.transact(user, addresses['market'], 'openPosition(uint256,uint256,bool)',
                           collateral, 1_500000, str(i % 2 == 0).lower())
        snapshots = []
        (output/'snapshots').mkdir()
        for i in range(snapshot_count):
            chain.transact(admin, addresses['oracle'], 'setPrice(uint256)', 2000_000000+i*1_000000)
            path = output/'snapshots'/f'accounts-{i:04d}.json'
            data = snapshot(chain, addresses, args.n, path)
            snapshots.append((path, data))
        if args.compare:
            from compare_pipeline import compare
            compare(args, output, chain, addresses, sequencer, auditor, snapshots,
                    prover, worker, prepare, keys, key_hashes, env, submit_proofs,
                    common_setup_ms=(time.perf_counter()-started)*1000,
                    preflight=comparison_preflight)
            return
        print('[5/7] GPU Merkle + witness -> fresh proofs -> off-chain verification', flush=True)
        command([sys.executable, ROOT/'pipeline/run.py', *[p for p, _ in snapshots],
                 '--keys', keys, '--out', output/'pipeline', '--backend', args.backend,
                 '--prover', worker, '--prepare', prepare, '--gpus', args.gpus,
                 '--epochs', args.epochs, '--warmup', args.warmup, '--provers-per-gpu', args.provers_per_gpu,
                 '--prover-threads', args.prover_threads, '--queue-depth', args.queue_depth, '--gpu-safety', args.gpu_safety,
                 '--cuda-wait', 'sleep', '--timeout', '120'], env=env, log=output/'pipeline.log')
        summary = json.loads((output/'pipeline/summary.json').read_text())
        if summary['verified_proofs'] != args.epochs or summary['backend'] != args.backend:
            raise RuntimeError('pipeline did not produce every requested proof')
        print('[6/7] Convert verified proofs, commit snapshots, submit actual proof transactions', flush=True)
        receipts = submit_proofs(chain, addresses, sequencer, auditor, snapshots,
                                 prover, keys, key_hashes, output/'pipeline', output,
                                 env, args.epochs)
        result = dict(status='PASS', backend=args.backend, n=args.n,
                      real_accounts=args.accounts, onchain_verified_epochs=len(receipts),
                      total_wall_ms=(time.perf_counter()-started)*1000,
                      addresses=addresses, key_sha256=key_hashes, pipeline=summary,
                      invalid_proofs_rejected=True, replays_rejected=True,
                      note='Sequencer commits the GPU root; the contract does not recompute the account root.')
        dump(output/'summary.json', result)
        print(f'[7/7] PASS: Anvil -> {args.backend} pipeline -> real on-chain verification\nArtifacts: {output}', flush=True)
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        log.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--n', type=int, default=1024)
    p.add_argument('--accounts', type=int, default=8, help='real positions; remaining circuit slots padded')
    p.add_argument('--epochs', type=int, default=2)
    p.add_argument('--keys', help='existing pipeline key directory; otherwise setup a new set')
    p.add_argument('--out', help='new artifact directory (default: unique out/anvil-e2e-* directory)')
    p.add_argument('--backend', choices=['gpu', 'cpu'], default='gpu', help='CPU mode still needs GPU preparation')
    p.add_argument('--gpus', default='0', help='visible GPU ordinals, as in pipeline/run.py')
    p.add_argument('--gpu-safety', choices=['async', 'blocking'], default='async')
    p.add_argument('--prover', help='override worker executable; must match selected backend')
    p.add_argument('--prepare', default='build/pipeline/prepare_worker')
    p.add_argument('--icicle-prefix', default='out/icicle-install', help='patched pipeline ICICLE installation')
    p.add_argument('--snapshot-count', type=int, help='export this many distinct snapshots; cycle them across epochs')
    p.add_argument('--provers-per-gpu', type=int, default=1)
    p.add_argument('--prover-threads', type=int, default=4)
    p.add_argument('--queue-depth', type=int, default=2)
    p.add_argument('--warmup', type=int, default=1)
    p.add_argument('--compare', action='store_true', help='paired pipeline-only vs real-chain comparison, one shared GPU worker pool')
    p.add_argument('--wait-gpus', action='store_true', help='wait for both selected GPUs to become idle instead of aborting')
    p.add_argument('--trials', type=int, default=3)
    p.add_argument('--seed', type=int, default=20261130)
    p.add_argument('--cpu-budget', type=int, default=16, help='logical CPU affinity budget in compare mode')
    p.add_argument('--port', type=int, default=0, help='new localhost Anvil port; 0 selects a free port')
    args = p.parse_args()
    def cancel(signum, _frame):
        # Run Python finally blocks so cancelling a background queue also closes
        # any Anvil/pipeline workers that have already started.
        raise KeyboardInterrupt(f'cancelled by signal {signum}')
    signal.signal(signal.SIGTERM, cancel)
    if args.out:
        output = (ROOT/args.out).resolve()
        output.mkdir(parents=True, exist_ok=False)
    else:
        (ROOT/'out').mkdir(exist_ok=True)
        output = Path(tempfile.mkdtemp(prefix='anvil-e2e-', dir=ROOT/'out'))
    dump(output/'config.json', vars(args))
    queue_lock = None
    try:
        if args.wait_gpus:
            if not args.compare:
                raise RuntimeError('--wait-gpus requires --compare')
            (ROOT/'out').mkdir(exist_ok=True)
            queue_lock = (ROOT/'out/gpu-compare-queue.lock').open('a+')
            try:
                fcntl.flock(queue_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                queue_lock.seek(0)
                raise RuntimeError('A queued comparison already exists: ' + queue_lock.read().strip())
            queue_lock.seek(0)
            queue_lock.truncate()
            queue_lock.write(json.dumps(dict(pid=os.getpid(), output=str(output)))+'\n')
            queue_lock.flush()
        run(args, output)
    except KeyboardInterrupt as error:
        dump(output/'FAILED.json', dict(status='CANCELLED', error=str(error)))
        print(f'Cancelled. Artifacts: {output}', file=sys.stderr)
        return 130
    except Exception as error:
        dump(output/'FAILED.json', dict(status='FAIL', error=str(error)))
        print(f'FAIL: {error}\nArtifacts: {output}', file=sys.stderr)
        return 1
    finally:
        if queue_lock is not None:
            queue_lock.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
