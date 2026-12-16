"""Offline controls for frame inspection, VRAM boundaries and comparison."""
from hashlib import sha256
from io import BytesIO
from contextlib import contextmanager
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import capture
from capture import WINDOW_PIN, token, vram
from prepare_build import BASE
from inspector import render
from report import inspect_trace, compare
from test_decoder import rows, wire, write, control


class Reports(unittest.TestCase):
    def test_native_window_identity(self):
        import apply_trace
        from execution import apply_execution
        self.assertEqual(len(bytes.fromhex(apply_trace.GPU_SHA256)), 32)
        pin = bytes.fromhex(BASE)
        for schema, files in (
            ('helworks.ps1.gpu.v1', [apply_execution.GPU_SHA256, apply_execution.HEADER_SHA256]),
            ('helworks.ps1.gpu.dispatch.v1', [
                'ab757987c6137580e5c121d9ac70e9f565463619aa56821b7daba6403c02f1d3',
                '81e0a0366c302f996556bc04f1b5bdce09113aa1fd0d4568ce3252fb0be1d273']),
            ('helworks.ps1.gpu.window.v1', [
                '9edce7e0f1ee139221ab596e65ca0ef4210dd9ed808bfa90636bfec2e49c9617']),
        ):
            pin = sha256(schema.encode('ascii') + b'\0' + pin + bytes.fromhex(''.join(files))).digest()
        self.assertEqual(WINDOW_PIN, pin.hex())
        import warm
        self.assertEqual(warm.WINDOW, WINDOW_PIN)
        self.assertEqual(warm.GPU, files[0])
        hashes = (
            'a1d2c0e8fd4ec3116337f6a023eabd49661d778b35938bc73e71700f7b898783',
            '1595969a8bcc2de963bb95b3048c2144d02ee47bd497a06ebf868ff93de030ea',
            '91c595312f2edf9cd03e141c9c70dbd130b3a33508796680e6a203f8479582de',
            '216a19a032e49c849014c301c34dc7f7c8945574905752f6c2844e6b3c56c922',
        )
        self.assertEqual(capture.WARM_PIN, sha256(b'helworks.ps1.gpu.warm.v1\0' + pin +
                         bytes.fromhex(''.join(hashes))).hexdigest())

    def test_delayed_clock(self):
        data = rows(0x020000ff,0,write(0x00100040,frame=2))
        for target in ('8000:256', '8000:256:4:1:1:1:gpu=8000'):
            data[0]['profile'] = target + ':after=1'
            self.assertTrue(inspect_trace(BytesIO(wire(data)))['summary']['complete'])
        for profile in ('100:2:after=1', '8000:2:after=0', '8000:2:after=2',
                        '8000:2:after=01', '8000:2:after=1:after=1', '8000:2:1:after=1'):
            data[0]['profile'] = profile
            self.assertRaises(ValueError, inspect_trace, BytesIO(wire(data)))
        for delay, cpu in ((True,8000), (-1,8000), (2,8000), (1,100)):
            with self.assertRaisesRegex(ValueError,'CPU switch'):
                capture.capture(None,None,None,dict(cpu_percent=cpu),2,10,cpu_after=delay)

    def test_cd_guard_requires_its_own_build_and_profile(self):
        import cd_pause
        self.assertEqual(cd_pause.WARM, capture.WARM_PIN)
        cdc = bytes.fromhex('64c5a333bb00b85655e61b56059c4b263f6a0f9036970cb809806d01ae525bfe')
        self.assertEqual(capture.WARMCD_PIN, sha256(b'helworks.ps1.gpu.warmcd.v1\0' +
                         bytes.fromhex(cd_pause.WARM) + cdc).hexdigest())
        for delay, speed in ((0,8),(1,1)):
            cfg = dict(cpu_percent=8000, io=dict(cd_read=speed))
            with self.assertRaisesRegex(ValueError,'CD pause guard'):
                capture.capture(None,None,None,cfg,2,10,cpu_after=delay,cd_pause_guard=True)

    def test_last_dispatch_window(self):
        tail = dict(last_draw_frame=325, trailing_frames=575)
        capture.require_activity(tail, 80, None)
        capture.require_activity(tail, 80, 575)
        with self.assertRaisesRegex(ValueError, 'idle for 575'):
            capture.require_activity(tail, 80, 574)
        with self.assertRaisesRegex(ValueError, 'after CPU switch'):
            capture.require_activity(tail, 325, 575)
        capture.require_activity(dict(last_draw_frame=900,trailing_frames=0), 330, 0)
        for dispatch, limit in ((False,1),(True,-1),(True,900),(True,True)):
            with self.assertRaisesRegex(ValueError,'idle frame limit'):
                capture.capture(None,None,None,{},900,100,
                                dispatch=dispatch,max_idle_frames=limit)

    def test_cross_frame(self):
        data = rows(control(0x04000002), 0x020000ff, write(0,source='dma'),
                    write(0x00100040,source='dma', frame=2))
        result = inspect_trace(BytesIO(wire(data)), frame=2)
        self.assertEqual(result['submittedDraws'],1)
        item, = result['draws']
        self.assertEqual(item['packet']['sources'],dict(cpu=1,dma=2))
        self.assertEqual(item['state']['dma_direction'],2)
        self.assertEqual(item['packet']['width'],64)
        self.assertEqual(item['packet']['height'],16)
        self.assertRaises(ValueError, inspect_trace, BytesIO(wire(data)), frame=3)

    def test_profile_and_command(self):
        data = rows(0x020000ff,0,0x00100040)
        def read():
            return inspect_trace(BytesIO(wire(data)))
        a = read()
        data[0]['profile'] = '100:2:gpu=8000'
        self.assertIsNone(compare(a,read())['firstChangedFrame'])
        data[1]['word'] = 0x0200ff00
        self.assertEqual(compare(a,read())['firstChangedFrame'],1)
        data[0]['content_sha256'] = 'a'*64
        self.assertRaises(ValueError, compare, a, read())

    def test_token(self):
        cfg = dict(cpu_percent=8000,ram_mib={'ram':256},gpu_percent=8000,
                   io=dict(card_write=1,card_read=2,cd_seek=4,cd_read=16))
        self.assertEqual(token(cfg),'8000:256:16:4:2:1:gpu=8000')
        self.assertEqual(token(dict(cpu_percent=100,ram_mib={'ram':2})),'100:2')

    def test_vram(self):
        class Client:
            drift = False
            def call(self, method, args):
                r, = args['ranges']
                epoch = 'f9#s2' if self.drift and r['address'] else 'f9#s1'
                boundary = dict(runtime_generation='test',stop_epoch=epoch,memory_mapping_epoch=epoch,
                                clocks=[dict(domain='mednafen.frame', value=9)])
                return (dict(state='frozen',consistency='frozen_boundary',total_bytes=r['length'],
                             boundary=boundary,reads=[dict(r,index=0,hex='00'*r['length'])]),False,0)
        c = Client()
        self.assertEqual(vram(c,'test',9),sha256(bytes(1<<20)).hexdigest())
        c.drift = True
        self.assertRaises(ValueError,vram,c,'test',9)
        self.assertRaises(ValueError,vram,c,'wrong',9)

    @unittest.skipUnless(os.getenv('PS1_GPU_NATIVE_TEST'),'optional native journals')
    def test_html(self):
        folder = Path(os.environ['PS1_GPU_NATIVE_TEST'])
        words, dispatch = folder/'sub.jsonl', folder/'exec.jsonl'
        page = render(words,dispatch,diagnostic=True)
        self.assertEqual(page.count('class="event"'),7)
        self.assertIn('Ensaio isolado do núcleo',page)
        self.assertIn('Triângulo com textura',page)
        self.assertIn('+1 quadro',page)
        one = render(words,dispatch,frame=3)
        self.assertNotIn('data-frame="1"',one)
        self.assertIn('data-frame="3"',one)

    @unittest.skipUnless(os.getenv('PS1_GPU_NATIVE_TEST') and os.getenv('HELWORKS_SWEET_TEMP'),
                         'requires a local binary bundle, test journals and a storage lease')
    def test_capture_offline(self):
        # Preserve the exact native events. Only the simulated run identity changes.
        bundle = Path(os.environ['PS1_GPU_NATIVE_TEST'])
        if not (bundle/'window/mednafen').is_file():
            self.skipTest('requires compiled window bundle')
        cfg = dict(cpu_percent=100,ram_mib={'ram':2},gpu_percent=125)
        digest = capture.experiment.digest(bundle/'window/mednafen')

        class Client:
            def __init__(self,binary,env,log):
                self.env = env
            def call(self,method,args):
                if method == 'status':
                    r = dict(frame=0,capability_revision=1,
                             launch_start=dict(controlled=True,boundary='pre_first_instruction'))
                elif method == 'debug':
                    r = dict(status='ok',applied_buttons=[])
                elif method == 'step':
                    for file,key in [('sub','TRACE'),('exec','EXECUTION')]:
                        events = (bundle/(file+'.jsonl')).read_bytes().splitlines(keepends=True)
                        prefix = 'HELWORKS_PS1_GPU_'
                        value = token(cfg)
                        if prefix+'CPU_AFTER' in self.env:
                            value += ':after=' + self.env[prefix+'CPU_AFTER']
                        header = dict(json.loads(events[0]),profile=value,
                                      run_id=self.env[prefix+'RUN_ID'],
                                      content_sha256=self.env[prefix+'CONTENT_SHA256'])
                        path = Path(self.env[prefix+key])
                        path.write_bytes(json.dumps(header).encode()+b'\n'+b''.join(events[1:]))
                    r = dict(status='completed',state='frozen',frame=3,unit='frames',count=3,requested=3)
                else:
                    raise AssertionError(method)
                return r,False,0

        @contextmanager
        def session(binary,media,path,platform,profile,*,factory):
            client = factory(binary,{},path)
            self.assertEqual(client.env['HELWORKS_PS1_GPU_FRAMES'],'3')
            self.assertEqual(client.env['SDL_VIDEODRIVER'],'dummy')
            active = dict(cfg,source=capture.hardware.ps1_source(cfg),verified=True)
            yield client,capture.hardware.make_report(platform,'mednafen','sha256:'+digest,
                'unit-test',capture.experiment.media_digest('ps1',media),profile,active)

        with TemporaryDirectory(dir=os.environ['HELWORKS_SWEET_TEMP']) as folder:
            root = Path(folder)
            media = root/'helengine_ps1.cue'
            media.write_bytes(b'FILE "helengine_ps1.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n')
            media.with_suffix('.bin').write_bytes(bytes(2352))
            with patch.object(capture.experiment,'session',session), \
                 patch.object(capture.experiment,'Mcp',Client), \
                 patch.object(capture,'vram',return_value='0'*64):
                result = capture.capture(bundle,media,root/'output',cfg,3,100)
            self.assertEqual(result['dispatch']['draws'],7)
            self.assertEqual(result['binding']['launch_id'],'unit-test')
            self.assertFalse(result['qualification'])
            if (bundle/'warm/mednafen').is_file():
                cfg['cpu_percent'] = 8000
                digest = capture.experiment.digest(bundle/'warm/mednafen')
                with patch.object(capture.experiment,'session',session), \
                     patch.object(capture.experiment,'Mcp',Client), \
                     patch.object(capture,'vram',return_value='0'*64):
                    result = capture.capture(bundle,media,root/'warm',cfg,3,100,cpu_after=2)
                self.assertEqual(result['cpuSchedule']['firstAcceleratedFrame'],3)
                self.assertEqual(result['dispatch']['header']['profile'],'8000:2:gpu=125:after=2')


if __name__ == '__main__':
    unittest.main()
