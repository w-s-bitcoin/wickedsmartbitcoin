"""Read public BCH block data. No wallet, listening socket, addresses or BTC inputs."""
import argparse
import hashlib
import ipaddress
import os
from pathlib import Path
import random
import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor

FIRST = 478559
PARENT = '0000000000000000011865af4122fe3b144e2cbeea86142e8ff2fb4107352d43'
FORK = '000000000000000000651ef99cb9fcbe0dadde1d424bd9f15ff20136191a5eec'
# Independently sourced BCH block after the last requested time. New runs
# can extend it, but must still agree at this checkpoint.
LAST = 982000
ANCHOR = '000000000000000000bbc6d74ea2d2f6280c95fb1bc480bfc67e714bf1ebbeda'
SEEDS = ('seed.flowee.cash', 'seed-bch.bitcoinforks.org', 'seed.bchd.cash',
         'btccash-seeder.bitcoinunlimited.info', 'seed.bch.loping.net')
MAGIC = bytes.fromhex('e3e1f3e8')
VERSION = 70016
BATCH = 500


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha2(raw):
    return hashlib.sha256(hashlib.sha256(raw).digest()).digest()


def read_exact(f, size):
    payload = f.read(size)
    if len(payload) != size:
        raise EOFError("short response")
    return payload


class Reader:
    def __init__(self):
        self.sock = self.f = None
        self.nodes = []

    def close(self):
        if self.f:
            self.f.close()
        if self.sock:
            self.sock.close()
        self.sock = self.f = None

    def send(self, command, payload=b''):
        self.sock.sendall(struct.pack('<4s12sI4s', MAGIC, command, len(payload),
                                     sha2(payload)[:4]) + payload)

    def receive(self, wanted):
        start = time.monotonic()
        while time.monotonic() - start < 120:
            magic, cmd, size, digest = struct.unpack('<4s12sI4s', read_exact(self.f, 24))
            cmd = cmd.rstrip(b'\0')
            check(magic == MAGIC and size <= (128 << 20 if cmd == b'block' else 2 << 20),
                  "unexpected message framing")
            data = read_exact(self.f, size)
            check(sha2(data)[:4] == digest, "invalid payload checksum")
            if cmd == b'ping':
                self.send(b'pong', data)
            if cmd in (b'notfound', b'reject'):
                raise ValueError("archive data unavailable")
            if cmd == wanted:
                return data
        raise TimeoutError("no matching message")

    def connect(self):
        if self.sock:
            return
        if not self.nodes:
            nodes = socket.getaddrinfo(random.choice(SEEDS), 8333, socket.AF_INET,
                                       socket.SOCK_STREAM)
            self.nodes = [x[4][0] for x in nodes if ipaddress.ip_address(x[4][0]).is_global]
            random.shuffle(self.nodes)
        check(self.nodes, 'no public BCH network addresses')
        addr = self.nodes.pop()
        self.sock = socket.create_connection((addr, 8333), timeout=7)
        self.sock.settimeout(45)
        self.f = self.sock.makefile('rb', 1 << 18)
        agent = b'/HistoricalStats:0.1/'
        net = bytes(18) + b'\xff\xff'
        self.send(b'version', struct.pack('<iQq', VERSION, 0, int(time.time())) +
                  net + socket.inet_aton(addr) + struct.pack('>H', 8333) +
                  net + bytes(6) + os.urandom(8) + bytes([len(agent)]) + agent + bytes(5))
        hello = self.receive(b'version')
        check(len(hello) >= 80 and hello[4] & 1, "not an archival source")
        self.send(b'verack')
        self.receive(b'verack')

    def headers(self, after, stop):
        self.send(b'getheaders', struct.pack('<iB', VERSION, 1) + after + stop)
        data = self.receive(b'headers')
        check(data and data[0] <= 253, 'invalid header count')
        n, start = (data[0], 1) if data[0] < 253 else (int.from_bytes(data[1:3], 'little'), 3)
        check(0 < n <= 2000 and len(data) == start+81*n, 'missing BCH headers')
        check(not any(data[start+80::81]), 'invalid header transaction count')
        return [data[p:p+80] for p in range(start, len(data), 81)]

    def blocks(self, hashes):
        # Bound outstanding data. Responses need not be in request order.
        self.send(b'getdata', bytes([len(hashes)]) + b''.join(
            struct.pack('<I', 2) + h for h in hashes))
        missing = set(hashes)
        while missing:
            block = self.receive(b'block')
            h = sha2(block[:80])
            check(len(block) > 80 and h in missing, "unexpected BCH block")
            missing.remove(h)
            yield h, block


def validate_headers(raw, end, anchor):
    check(len(raw) == (end-FIRST+1)*80, 'header count')
    parent = bytes.fromhex(PARENT)[::-1]
    hashes = []
    for i in range(0, len(raw), 80):
        header = raw[i:i+80]
        check(header[4:36] == parent, 'header chain gap')
        parent = sha2(header)
        hashes.append(parent)
    check(hashes[0][::-1].hex() == FORK and hashes[LAST-FIRST][::-1].hex() == ANCHOR
          and parent[::-1].hex() == anchor, 'anchor mismatch')
    return hashes


def headers(root, end, anchor, provisional=0):
    check(end >= LAST and len(bytes.fromhex(anchor)) == 32, 'checkpoint')
    path = root / f'headers-{end}.bin'
    earlier = sorted((int(p.stem.split('-')[1]), p)
                     for p in root.glob('headers-*.bin') if p != path)
    if not path.exists():
        raw = bytearray()
        if earlier:
            previous, old = earlier[-1]
            check(previous < end, 'use a fresh cache for a shorter chain')
            # The rolling reader may replace its unprocessed confirmations.
            # A change in any processed block still requires manual review.
            raw.extend(old.read_bytes())
            if previous > LAST and provisional:
                del raw[-provisional*80:]
                previous -= provisional
            check(len(raw)==(previous-FIRST+1)*80, 'partial cache')
        reader = Reader()
        errors = 0
        stop = bytes.fromhex(anchor)[::-1]
        try:
            while len(raw)//80 < end-FIRST+1:
                try:
                    prev = sha2(raw[-80:]) if raw else bytes.fromhex(PARENT)[::-1]
                    reader.connect()
                    for header in reader.headers(prev, stop):
                        check(header[4:36] == prev, "disconnected headers")
                        prev = sha2(header)
                        raw.extend(header)
                        if prev == stop:
                            break
                    errors = 0
                except (OSError, ValueError, EOFError) as e:
                    reader.close()
                    errors += 1
                    if errors >= 10:
                        raise
                    print('Retry headers:', e, flush=True)
        finally:
            reader.close()
        validate_headers(raw, end, anchor)
        partial = path.with_suffix('.part')
        partial.write_bytes(raw)
        partial.replace(path)
    raw = path.read_bytes()
    for height, old in earlier:
        if height<end:
            fixed = old.read_bytes()
            if height > LAST and provisional:
                fixed = fixed[:-provisional*80]
            check(raw.startswith(fixed), 'BCH ancestry changed, review offline')
    return raw, validate_headers(raw, end, anchor)


def download(root, hashes, stop, workers, begin=FIRST):
    from queue import Queue, Empty
    tasks = Queue()
    chunks = root/'blocks'
    chunks.mkdir(exist_ok=True)
    for start in range(begin, stop+1, BATCH):
        last = min(start+BATCH-1, stop)
        path = chunks/f'{start}-{last}.bin'
        if not path.exists():
            tasks.put((start, last, path))
    print('BCH batches required:', tasks.qsize(), flush=True)

    def worker():
        reader = Reader()
        try:
            while True:
                try:
                    lo, hi, path = tasks.get_nowait()
                except Empty:
                    return
                tmp = path.with_suffix('.part')
                with tmp.open('wb') as f:
                    for first in range(lo, hi+1, 48):
                        want = hashes[first-FIRST:min(first+48, hi+1)-FIRST]
                        got = {}
                        for retry in range(12):
                            try:
                                reader.connect()
                                for key, block in reader.blocks([h for h in want if h not in got]):
                                    got[key] = block
                                break
                            except (OSError, EOFError, ValueError):
                                reader.close()
                                if retry == 11:
                                    raise
                        for key in want:
                            f.write(struct.pack('<I', len(got[key])))
                            f.write(got[key])
                tmp.replace(path)
                if tasks.qsize() % 20 == 0 or lo == FIRST:
                    print('Through batch ending', hi, 'remaining to start', tasks.qsize(), flush=True)
        finally:
            reader.close()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(worker) for _ in range(workers)]
        for future in futures:
            future.result()


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--end', type=int, default=LAST)
    parser.add_argument('--anchor', default=ANCHOR)
    parser.add_argument('--through', type=int, help='UTC timestamp, default headers only')
    parser.add_argument('--workers', type=int, choices=range(1, 7), default=4)
    args = parser.parse_args()
    args.root.mkdir(exist_ok=True)
    raw, hashes = headers(args.root, args.end, args.anchor)
    print('Verified', len(hashes), 'linked BCH headers', FIRST, args.end, flush=True)
    if args.through:
        stop = next(i+FIRST-1 for i in range(len(hashes))
                    if struct.unpack_from('<I', raw, i*80+68)[0] > args.through)
        print('Last BCH height', stop, flush=True)
        download(args.root, hashes, stop, args.workers)
