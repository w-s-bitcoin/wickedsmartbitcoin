"""Isolated disclosure feed, receipt, cutoff and publication tests."""
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts.automation import _bch as feed

sys.path.insert(0, str(Path(__file__).resolve().parent/'quantum_offchain'))
import worker
import reports
sys.path.pop(0)


def point(h):
    grid = [[t, 100, 2, 1, 3536, 50, 1, 1, 1098, 150, 3, 2, 4634]
            for t in (feed.SLIDER if h > 980000 else feed.PRESETS)]
    return [h, f"{h:064x}", 1000, 200, 1798562504, 1, 695636, 1628899200, grid]


def proof(with_script=True, name='test.csv'):
    out = io.BytesIO()
    script = '52' + ('21'+'02'+'00'*32)*2 + '52ae'
    with zipfile.ZipFile(out,'w') as z:
        z.writestr(name, 'coin,Network,Snapshot Height,address,amount,redeem script/ public key\n'
                   + 'BTC,BTC,982100,3'+'A'*33+',1.5,'+(script if with_script else '')+'\n')
    return out.getvalue()


class Offchain(unittest.TestCase):
    listed = 'https://static.okx.com/cdn/okx/por/chain/por_csv_2026120300_V2.zip'
    original = listed.replace('_V2', '_V1')
    member = 'okx_por_2026120300_V1.csv'
    audit = dict(download=listed, auditId='506224545', createTime=1796227200000)
    listing = json.dumps(json.dumps(dict(auditList=[audit]))).encode()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.repo = root/'repos/site'
        self.base = root/'onchain/quantum-offchain'
        self.base.mkdir(parents=True,mode=0o700)
        self.run = root/'job'
        self.run.mkdir()
        self.source = self.base/'ready.json'
        self.rows = [point(h) for h in range(700000,980001,10000)] + [point(982100)]
        self.good = feed.encode(self.rows,offchain=True)

    def stage(self,raw,block=None):
        self.source.write_bytes(raw)
        self.source.chmod(0o600)
        return feed.stage_offchain(self.repo,self.run,982100,block or self.rows[-1][1])

    def test_publication(self):
        self.assertFalse(self.stage(self.good, '0'*64))
        self.assertFalse(self.stage(self.good[:-1]))
        self.assertFalse(self.stage(feed.encode(self.rows)))
        self.assertFalse(self.stage(feed.encode(self.rows[1:],offchain=True)))
        self.assertTrue(self.stage(self.good))
        path = self.run/'preparing'/feed.OFFCHAIN_DEST
        for index, value in ((5,0),(6,982101),(7,0)):
            bad = [*self.rows[:-1],point(982100)]
            bad[-1][index] = value
            self.assertFalse(self.stage(feed.encode(bad,offchain=True)))
        self.rows[-1][-1][0][11] -= 1
        self.assertFalse(self.stage(feed.encode(self.rows,offchain=True)))
        self.assertEqual(path.read_bytes(),self.good)
        self.source.chmod(0o644)
        self.assertFalse(feed.stage_offchain(self.repo,self.run,982100,self.rows[-1][1]))

    def test_script_scope(self):
        script = Path('webapps/quantum_exposure_v3/assets/bch.js').read_text()+"""
const assert = require("node:assert/strict");
const f = JSON.parse(require("node:fs").readFileSync(0));
(async()=>{
  await assert.rejects(QuantumBch.validate(f));
  const i=await QuantumBch.validate(f,true), r=i.get(982100);
  assert.deepEqual(QuantumBch.select(r,["P2SH"]),[100,2,1,3536]);
  assert.deepEqual(QuantumBch.select(r,["P2WSH"],7000),[50,1,1,1098]);
  assert.deepEqual(QuantumBch.select(r,["All"]),[150,3,2,4634]);
  assert.deepEqual(QuantumBch.select(r,["P2PKH","P2WPKH"]),[0,0,0,0]);
  assert.equal(QuantumBch.match(i,982100,r.block,{supply_sats:999,exposed_supply_sats:200}),null);
  f.rows[1][5]++;
  await assert.rejects(QuantumBch.validate(f,true));
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        subprocess.run(['node','-e',script],input=self.good,check=True)

    def test_proofs(self):
        ledger = dict(reports={})
        seed = dict(q3='', keys=['0c'+'11'*20])
        raw = proof()
        with patch.object(reports,'reconcile',side_effect=ValueError('amount')):
            with self.assertRaises(ValueError):
                reports.admit('okx',raw,ledger,seed)
        self.assertEqual(ledger,dict(reports={}))
        with patch.object(reports,'reconcile') as check:
            self.assertEqual(reports.admit('okx',proof(False),ledger,seed),'no-public-scripts')
            self.assertEqual(reports.admit('okx',raw,ledger,seed,lambda:86401),'accepted')
            self.assertEqual(reports.admit('okx',raw,ledger,seed),'known')
            check.assert_called_once()
        self.assertEqual(len(worker.programs(worker.eligible(seed,ledger,172799)[0])),1)
        keys, dates = worker.eligible(seed,ledger,172800)
        self.assertEqual(dates,[172800])
        self.assertEqual(len(worker.programs(keys)),2)
        ledger['reports']['repeat']=next(iter(ledger['reports'].values()))
        self.assertEqual(worker.eligible(seed,ledger,172800)[0],keys)
        with patch.object(worker,'header',lambda h:dict(mediantime=2*h)):
            self.assertEqual(worker.first_height(1964001,982100,None),982001)

    def test_poll_preserves_accepted_files(self):
        worker.save_seal(self.base/'seed.json',dict(q3='',keys=[]))
        worker.save_seal(self.base/'reports.json',dict(files={},reports={},sources={},polled=0))
        link=b'https://static.okx.com/cdn/okx/por/chain/example.zip'
        def fetch(url,limit,etag=None):
            if url == reports.LISTINGS['block']:
                raise ValueError('unavailable')
            if url == reports.LISTINGS['okx']:
                return link,None
            self.assertEqual(url,link.decode())
            return proof(),'test'
        with patch.object(reports,'fetch',fetch),patch.object(reports,'reconcile'):
            reports.poll(self.base)
        old = worker.read_seal(self.base/'reports.json')
        self.assertEqual(len(old['reports']),1)
        self.assertEqual(len(list((self.base/'evidence').glob('*.zip'))),1)
        with patch.object(reports,'fetch',side_effect=OSError('offline')):
            reports.poll(self.base)
        new = worker.read_seal(self.base/'reports.json')
        self.assertEqual(old['reports'],new['reports'])
        self.assertEqual(old['files'],new['files'])

    def test_okx_report_identity(self):
        edition = reports.first_edition(self.listing.decode(), self.listed)
        self.assertEqual(edition['url'], self.original)
        self.assertEqual(edition['snapshot'], 1796227200)
        self.assertIsNone(reports.first_edition(self.listing.decode(), self.original))
        self.assertIsNone(reports.first_edition(self.listing.decode(), self.listed.replace('static.', 'other.')))
        self.assertIsNone(reports.first_edition(self.listed, self.listed))
        for audits in ([dict(self.audit,createTime=0)], [self.audit]*2, [dict(self.audit,download=self.original)]):
            with self.assertRaises(ValueError):
                reports.first_edition(json.dumps(dict(auditList=audits)), self.listed)
        ledger = dict(reports={})
        with patch.object(reports,'header',return_value=dict(time=1796227201)), \
             patch.object(reports,'reconcile') as check:
            for name in ('test.csv', self.member):
                with self.assertRaises(ValueError):
                    reports.admit('okx',proof(name=name),ledger,dict(q3=''),edition=edition)
            check.assert_not_called()
        self.assertFalse(ledger['reports'])

    def test_okx_404_then_correction(self):
        worker.save_seal(self.base/'seed.json',dict(q3='',keys=[]))
        worker.save_seal(self.base/'reports.json',dict(files={},reports={},sources={},polled=0))
        requests = []
        def fetch(url, limit, etag=None):
            if url == reports.LISTINGS['block']:
                raise OSError()
            if url == reports.LISTINGS['okx']:
                return self.listing,None
            requests.append((url,etag))
            if url == self.listed:
                if response == 'repaired':
                    return proof(name='okx_por_2026120300_V2.csv'),'updated'
                if response == 'outage':
                    raise ValueError('issuer HTTP 503')
                raise reports.MissingFile('issuer HTTP 404')
            self.assertEqual(url,self.original)
            return (None,'v1') if etag else (proof(name=self.member),'v1')
        def header(h):
            return dict(time=1796227200+h-982100,hash='anchor')
        def poll():
            reports.poll(self.base)
            return worker.read_seal(self.base/'reports.json')
        with patch.object(reports,'fetch',fetch),patch.object(reports,'header',header), \
             patch.object(reports,'reconcile') as check:
            response = 'outage'
            self.assertFalse(poll()['reports'])
            self.assertEqual(requests,[(self.listed,None)])
            response = 'missing'
            old = poll()
            self.assertEqual(len(old['reports']),1)
            record = next(iter(old['reports'].values()))
            self.assertEqual(record['edition']['audit'],'506224545')
            self.assertEqual(check.call_args.args[:2],(982100,'anchor'))
            self.assertIn(self.original,old['files'])
            self.assertNotIn(self.listed,old['files'])
            self.assertEqual(old['sources']['okx']['missing'][self.listed]['result'],'accepted')
            self.assertEqual(poll()['reports'], old['reports'])
            self.assertEqual(requests[-2:],[(self.listed,None),(self.original,'v1')])
            self.assertEqual(check.call_count,1)
            response = 'repaired'
            repaired = poll()
            self.assertEqual(requests[-1],(self.listed,None))
            self.assertNotIn('missing',repaired['sources']['okx'])
            self.assertEqual(repaired['reports'],old['reports'])
            self.assertEqual(repaired['files'][self.listed]['status'],'known')
            self.assertEqual(len(list((self.base/'evidence').glob('*.zip'))),1)

    def test_watch_cadence_and_replacement_block(self):
        worker.save_seal(self.base/'reports.json',dict(polled=100))
        (self.base/'status.json').write_text(json.dumps(dict(node=982100,state='waiting')))
        clock = [100]
        times = iter([160, 100+21600, 100+21601])
        def tick(_):
            clock[0] = next(times)
        with patch.object(worker.time,'time',lambda:clock[0]), \
             patch.object(worker.time,'monotonic',lambda:clock[0]), \
             patch.object(worker.time,'sleep',tick), \
             patch.object(worker,'publish',side_effect=['original','replacement']) as publish, \
             patch.object(worker,'rpc',return_value='replacement'), \
             patch.object(worker.subprocess,'Popen') as child:
            child.return_value.poll.return_value = 0
            with self.assertRaises(StopIteration):
                worker.watch(self.base,self.base)
            self.assertEqual(publish.call_count,2)
            child.assert_called_once()
            self.assertEqual(child.call_args.args[0][-1],'poll')

    def test_milestone_and_reorg(self):
        archive = feed.encode(self.rows[:-1],offchain=True)
        (self.base/'archive.json').write_bytes(archive)
        worker.save_seal(self.base/'seed.json',dict(archive=worker.digest(archive)))
        worker.save_seal(self.base/'reports.json',dict(reports={}))
        def block(cmd,h):
            return worker.SEED_HASH if h==worker.SEED_HEIGHT else f'{h:064x}'
        with patch.object(worker,'rpc',block),patch.object(worker,'live',side_effect=lambda *args:point(args[-2])):
            worker.publish(self.base,None,990000)
            worker.publish(self.base,None,990001)
            old = self.source.read_bytes()
            self.assertEqual([x[0] for x in feed.decode(old,offchain=True)][-2:],[990000,990001])
            with patch.object(worker,'rpc',return_value='wrong'):
                with self.assertRaises(ValueError):
                    worker.publish(self.base,None,990002)
            self.assertEqual(self.source.read_bytes(),old)
