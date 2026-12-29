"""Offline regression tests. No node, database or real key material needed."""
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from blocks import FIRST, sha2
from report import boundaries, rows, source_coverage
from unittest.mock import patch
import refresh
from _bch import SLIDER, encode, decode


def stamp(t):
    return bytes(68)+struct.pack('<I',t)+bytes(8)


def tx(script, out_script):
    return (bytes(4)+b'\x01'+bytes(36)+bytes([len(script)])+script+bytes(4)+b'\x01'+
            bytes(8)+bytes([len(out_script)])+out_script+bytes(4))


def block(txs):
    level = list(map(sha2, txs))
    while len(level)>1:
        if len(level)%2:
            level.append(level[-1])
        level = [sha2(a+b) for a,b in zip(level[::2],level[1::2])]
    return bytes(36)+level[0]+bytes(12)+bytes([len(txs)])+b''.join(txs)


def program(key):
    return hashlib.new('ripemd160',hashlib.sha256(key).digest()).digest()


class ClockTests(unittest.TestCase):
    def test_contiguous_prefix_includes_equal_excludes_late_parent(self):
        raw = b''.join(map(stamp,[3,4,8,5,12]))
        points = [(480000,'',4),(490000,'',6),(500000,'',8)]
        self.assertEqual(boundaries(raw,points),[FIRST+1,FIRST+1,FIRST+3])
        with self.assertRaises(ValueError):
            boundaries(raw,[(480000,'',12)])

    def test_export_is_btc_only(self):
        data = list(rows([[480000,'',5,500000000,5,200000000,2]],[FIRST],stamp(3),
                         [bytes(32)],[[480000,100000000,1,1,1,1,1]]))
        self.assertEqual(data[0]['combined_exposed_btc'],'3.00000001')
        self.assertEqual(data[0]['additional_btc'],'1.00000001')
        self.assertEqual(data[0]['created_since_split_btc'],'1.00000000')
        with self.assertRaises(ValueError):
            list(rows([[480000,'',5,100,5,80,2]],[FIRST],stamp(3),
                      [bytes(32)],[[480000,20,2,1,1,1,1]]))


class RollingTests(unittest.TestCase):
    def test_new_height_and_milestone_revisit(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            (base/'cache').mkdir()
            (base/'recent-981565.bin').write_bytes(b'test')
            (base/'cache/headers-981571.bin').write_bytes(b'test')
            digest = hashlib.sha256(b'test').hexdigest()
            (base/'coverage.json').write_text(refresh.json.dumps(
                dict(cut=981565,end=981571,index=digest,headers=digest)))

            def point(h,cut):
                return [h,f'{h:064x}',100,10,1502410000,cut,f'{cut:064x}',1502407559,
                        [[level]+[0]*12 for level in SLIDER]]

            ready = base/'ready.json'
            initial = [point(h,981563) for h in range(480000,980001,10000)]
            ready.write_bytes(encode(initial+[point(989999,981563)]))
            called = []

            def live(base,binary,raw,limit,h,old):
                called.append((h,old[0]))
                return point(h,limit)

            with patch.object(refresh,'rpc',side_effect=lambda method,h:f'{h:064x}'), \
                 patch.object(refresh,'live_row',side_effect=live), \
                 patch.object(refresh,'cutoff',return_value=981565):
                refresh.publish(base,base,990000)
                refresh.publish(base,base,990008)
            self.assertEqual(called,[(990000,989999),(990008,990000)])
            data = ready.read_bytes()
            self.assertEqual([r[0] for r in decode(data)[-2:]], [990000,990008])
            # Even a valid-looking grid on the wrong BTC branch is discarded.
            with patch.object(refresh,'rpc',return_value='f'*64), \
                 patch.object(refresh,'live_row',side_effect=live), \
                 patch.object(refresh,'cutoff',return_value=981565):
                with self.assertRaises(ValueError):
                    refresh.publish(base,base,990009)
            self.assertEqual(ready.read_bytes(),data)

    def test_prefix_clock(self):
        with patch.object(refresh,'FIXED',FIRST):
            raw = b''.join(map(stamp,[1,5,9,7]))
            self.assertEqual(refresh.cutoff(raw,FIRST+3,8), FIRST+1)
            self.assertEqual(refresh.cutoff(raw,FIRST+3,9), FIRST+3)


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.bin = Path(os.environ['BCH_BUILD']).resolve()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)

    def scan(self, data, good=True):
        p = self.path
        (p/'headers').write_bytes(b''.join(b[:80] for b in data))
        end = FIRST+len(data)-1
        (p/f'{FIRST}-{end}.bin').write_bytes(b''.join(struct.pack('<I',len(b))+b for b in data))
        run = subprocess.run([self.bin/'fork',p/'headers',p,p/'events',str(FIRST),str(end)],
                             capture_output=True)
        if good:
            self.assertEqual(run.returncode,0,run.stderr)
        else:
            self.assertNotEqual(run.returncode,0)
        return p/'events'/f'{FIRST}-{end}.events'

    def test_standard_repeats_coinbase_and_unrelated_data(self):
        key = b'\x02'+bytes(range(32))
        script = b'\x41'+bytes(65)+b'\x21'+key
        k2 = b'\x03'+bytes(range(32))
        bare = b'\x51\x21'+k2+b'\x51\xae'
        k3 = b'\x04'+bytes(64)
        p2pk = b'\x41'+k3+b'\xac'
        coinbase = tx(script,b'\x6a'+p2pk)
        a = block([coinbase,tx(b'\x00'+bytes([len(bare)])+bare,b'')])
        b = block([coinbase,tx(script,p2pk)])
        path = self.scan([a,b,b])
        data = dict(struct.iter_unpack('<20sI',path.read_bytes()))
        self.assertEqual(data,{program(key):FIRST+1,program(k2):FIRST,program(k3):FIRST+1})
        self.assertEqual(source_coverage(self.path,FIRST+2)['transactions'],6)
        path.write_bytes(bytes(path.stat().st_size))
        with self.assertRaises(ValueError):
            source_coverage(self.path,FIRST+2)

    def test_bad_merkle_and_incomplete_payload(self):
        b = block([tx(bytes(5),b'')])
        self.assertFalse(self.scan([b[:-1]+b'\x02'],False).exists())
        self.assertFalse(self.scan([b[:-3]],False).exists())

    def test_shared_group_threshold_and_union(self):
        overlay = self.bin/'overlay'
        if not overlay.exists():
            self.skipTest("build the optional overlay with matching v3 headers")
        p = self.path
        (p/'bounds').write_text(f'480000 {FIRST}\n490000 {FIRST+1}\n500000 {FIRST+2}\n')
        # Neither family alone reaches 1 BTC. Together they are one group.
        k = bytes([1])*20
        (p/'windows').write_bytes(struct.pack('<20sHHqBB6x',k,0,3,65000000,0,1)
                                   + struct.pack('<20sHHqBB6x',k,0,2,35000000,1,0))
        (p/'events').write_bytes(b''.join(struct.pack('<20sI',k,FIRST+i) for i in (2,1)))
        subprocess.run([overlay,'index',p/'index'], input=str(p/'events'),text=True,check=True)
        result = subprocess.check_output([overlay,'history',p/'index',p/'windows',p/'bounds'],text=True)
        before, during, after = [list(map(int,line.split()[1:])) for line in result.splitlines()]
        self.assertEqual(before[9:13], [0,0,0,0])
        self.assertEqual(during[9:12], [100000000,2,1])
        self.assertEqual(during[1:13], during[14:26])
        self.assertLess(during[12], during[4]+during[8])
        self.assertEqual(after[9:12], [65000000,1,1])
        self.assertEqual(after[22:26], [0,0,0,0])

    def test_no_future_or_duplicate_exposure(self):
        p = self.path
        with (p/'milestones.tsv').open('w') as f, (p/'bounds.tsv').open('w') as bounds:
            for i in range(3):
                h = 480000+i*10000
                print(h,'hash',5+i,*([1000,100,100,10]*3),file=f)
                print(h,FIRST+i,file=bounds)
        # [start,end) is clipped at spend or the first BTC disclosure.
        # Include two outputs to a shared key and a later fresh deposit.
        windows = [(1,0,2,40,0,1),(1,1,3,21,1,0),(2,0,1,11,0,1),
                   (3,0,3,16,1,1),(4,1,3,1,0,0)]
        (p/'windows.bin').write_bytes(b''.join(struct.pack('<20sHHqBB6x',bytes([x])*20,*rest)
                                              for x,*rest in windows))
        events = [(1,1),(1,0),(2,2),(3,2)]
        (p/f'{FIRST}-{FIRST+2}.events').write_bytes(b''.join(
            struct.pack('<20sI',bytes([x])*20,FIRST+y) for x,y in events))
        subprocess.run([self.bin/'history','tally',p,p],check=True,capture_output=True)
        total = [list(map(int,s.split())) for s in (p/'delta.tsv').read_text().splitlines()]
        self.assertEqual(total,[[480000,40,1,0,0,40,1],[490000,40,1,21,1,40,1],
                                [500000,0,0,37,2,16,1]])


if __name__ == '__main__':
    unittest.main()
