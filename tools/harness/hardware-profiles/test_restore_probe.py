"""Offline checks of the PS1 bank test, guest replay and monotonic host frames."""
from pathlib import Path
import unittest
from unittest.mock import patch

from ps1 import restore_probe as probe


class Guest:
    def __init__(self):
        self.ram = {}
        self.frame = self.guest = 0
        self.epoch = 1
        self.mutate_stop = False
        self.writes = []

    def call(self, name, args):
        if name == 'status':
            r = dict(frame=self.frame, capability_revision='test',
                     launch_start=dict(controlled=True,boundary='pre_first_instruction'))
        elif name == 'debug':
            r = dict(status='ok',applied_buttons=[])
        elif name == 'step':
            count = args['count']
            self.frame += count
            self.guest += count
            r = dict(status='completed',state='frozen',frame=self.frame,
                     requested=count,count=count,unit='frames')
        elif name == 'write_memory':
            address = int(args['address'],16)
            self.writes.append(address)
            self.ram[address] = args['hex']
            r = dict(written=4)
        elif name == 'read_memory_batch':
            epoch = f'f{self.frame}#s{self.epoch}'
            if self.mutate_stop:
                self.epoch += 1
            boundary = dict(runtime_generation='test',stop_epoch=epoch,memory_mapping_epoch=epoch,
                            clocks=[dict(domain='mednafen.frame',value=self.frame)])
            reads = [dict(item,index=i,hex=self.ram.get(item['address'],'00000000'))
                     for i,item in enumerate(args['ranges'])]
            r = dict(state='frozen',consistency='frozen_boundary',reads=reads,
                     total_bytes=4*len(reads),boundary=boundary)
        else:
            raise AssertionError(name)
        return r,False,0


class RestoreTests(unittest.TestCase):
    def run_probe(self, fault=None):
        guest = Guest()
        hw = dict(launch_id='test',content_sha256='0'*64,requested=dict(ram_mib=dict(ram=256)))

        def save(*args,**kw):
            return dict(files={},ram=guest.ram.copy(),guest=guest.guest)

        def restore(call,cp,**kw):
            guest.ram = cp['ram'].copy()
            guest.guest = cp['guest']
            if fault == 'ram':
                guest.ram[(256<<20)-4] = '00000000'
            if fault == 'video':
                guest.guest += 1

        def video(client,launch,frame):
            if fault == 'static':
                return 'static'
            return str(guest.guest + int(fault == 'replay' and frame == 948))

        with patch.object(probe.checkpoint,'save',save), patch.object(probe.checkpoint,'restore',restore), \
             patch.object(probe.capture,'vram',video), patch.object(probe.hardware,'binding',return_value={}):
            result = probe.exercise(guest, hw, Path('unused'))
        addresses = [((i+1)<<21)-4 for i in range(1,128)]
        self.assertEqual(guest.writes, addresses*2)
        self.assertEqual(result['hostFrames'],[900,924,948])
        self.assertEqual(result['restoredExpansionMarkers'],127)
        self.assertFalse(result['qualification'])

    def test_replay(self):
        self.run_probe()

    def test_corruption(self):
        for fault in ('ram','video','static','replay'):
            with self.subTest(fault=fault),self.assertRaises(ValueError):
                self.run_probe(fault)

    def test_stop_changed(self):
        guest = Guest()
        guest.mutate_stop = True
        with self.assertRaisesRegex(ValueError,'RAM stop changed'):
            probe.banks(lambda name,args: guest.call(name,args)[0], 'test', 0)
