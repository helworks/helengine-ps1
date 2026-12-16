"""Synthetic private journal records only. These tests never open a guest."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import struct
from unittest import TestCase
from unittest.mock import Mock, patch

import audit_route as audit


def event(tool, args, response, failed=False):
    return audit.encode(dict(tool=tool, args=args, response=response, failed=failed)) + b'\n'


class VideoTests(TestCase):
    def setUp(self):
        from PIL import Image
        stream = BytesIO()
        image = Image.new('RGB', (2, 1), (7, 19, 211))
        image.save(stream, format='PNG')
        self.raw = stream.getvalue()
        self.directory = Path('/capture/frames/A1')
        self.saved = '/capture/frames/A1/000001.png'
        self.row = dict(frame=1, image=dict(width=2, height=1, rgb=sha256(image.tobytes()).hexdigest()))
        self.provenance = dict(byte_len=len(self.raw), sha256=sha256(self.raw).hexdigest())
        self.reply = dict(kind='image', mime_type='image/png', saved_path=self.saved,
                          provenance=self.provenance)

    def verify(self, reply, row=None, path=None):
        raw = event('screenshot', dict(save_path=path or self.saved), reply)
        journal = audit.Journal(BytesIO(raw), 'graph')
        with patch.object(Path, 'is_file', return_value=True), patch.object(Path, 'is_symlink', return_value=False), \
                patch.object(Path, 'read_bytes', return_value=self.raw):
            return audit.screenshot(journal, self.directory, row or self.row)

    def test_exact_frame_and_generation(self):
        self.assertEqual(self.verify(self.reply), self.provenance['sha256'])
        for path in ('/capture/frames/A2/000001.png', '/capture/frames/A1/000002.png'):
            with self.assertRaisesRegex(ValueError, 'wrong call'):
                self.verify(self.reply, path=path)
            with self.assertRaisesRegex(ValueError, 'receipt'):
                self.verify(dict(self.reply, saved_path=path))

    def test_png_hash_and_length(self):
        for change in (dict(sha256='a'*64), dict(byte_len=len(self.raw)-1)):
            with self.assertRaisesRegex(ValueError, 'provenance'):
                self.verify(dict(self.reply, provenance=self.provenance | change))

    def test_correct_png_wrong_dense_data(self):
        for change in (dict(rgb='a'*64), dict(width=1, height=2)):
            with self.assertRaisesRegex(ValueError, 'pixels|dimensions'):
                self.verify(self.reply, dict(self.row, image=self.row['image'] | change))

    def test_reject_corrupt_stream_with_matching_receipt(self):
        self.raw = self.raw[:-16]
        with self.assertRaises((OSError, SyntaxError, ValueError)):
            self.verify(dict(self.reply, provenance=dict(byte_len=len(self.raw), sha256=sha256(self.raw).hexdigest())))


class IdentityTests(TestCase):
    def sample(self, frame, address, data, plan=None, pc=0, epoch='f0#s0'):
        region = dict(memory_type='ram', address=address-0x80000000, length=len(data))
        boundary = dict(stop_epoch=epoch, memory_mapping_epoch=epoch, runtime_generation='launch',
                        clocks=[dict(domain='mednafen.frame', value=frame)])
        response = dict(state='frozen', consistency='frozen_boundary', total_bytes=len(data),
                        reads=[dict(region, index=0, hex=data.hex())], boundary=boundary)
        raw = event('read_memory_batch', dict(ranges=[region]), response)
        journal = audit.Journal(BytesIO(raw), 'graph')
        journal.owner = {'launch': 'launch'}
        journal.boundary = boundary
        samples = {}
        audit.identity_probe(journal, dict(frame=frame, epoch='f0#s0', pc=pc), plan or {}, samples)
        self.assertEqual(journal.count, 1)
        return samples

    def test_function_range_bytes_and_epoch(self):
        start = 0x80012340
        plan = {1425: ('PinnedStream4Read', start, b'12345678')}
        self.sample(1425, start, b'12345678', plan, start+4)
        for data, pc, epoch in [(b'12345678', start+8, 'f0#s0'), (b'12345679', start, 'f0#s0'),
                                (b'12345678', start, 'f0#s1')]:
            with self.assertRaises(ValueError):
                self.sample(1425, start, data, plan, pc, epoch)

    def test_diagnostics_and_final_snapshot(self):
        address, size = audit.DIAGNOSTICS
        samples = {}
        for frame in (1200, 2440, 2700, 2799, 3230, 3300):
            data = struct.pack('<8I', 0x48454650, 2, 14, frame-100, frame, int(frame == 1200), 1, 0)
            samples.update(self.sample(frame, address, data))
        ram = bytes(address-0x80000000) + data
        audit.verify_probes(samples, ram)
        with self.assertRaisesRegex(ValueError, 'final diagnostics'):
            audit.verify_probes(samples, ram[:-size])
        samples[2799]['completedFrames'] = samples[2700]['completedFrames']
        with self.assertRaisesRegex(ValueError, 'stalled phase'):
            audit.verify_probes(samples, ram)
        for seq, transition in [(1, 1), (2, 0), (2, 2)]:
            with self.assertRaisesRegex(ValueError, 'invalid frame diagnostics'):
                self.sample(1200, address, struct.pack('<8I', 0x48454650, seq, 14, 1, 1, transition, 1, 0))


class JournalTests(TestCase):
    def test_stdio_requires_every_reply_before_claiming_controller_refusals(self):
        path = Mock()
        for contents in (b'', b'\n'.join([audit.encode(dict(jsonrpc='2.0', id=1))] * 15)):
            path.read_bytes.return_value = contents
            with self.assertRaisesRegex(ValueError, 'stdio order'):
                audit.verify_stdio(path, [], 'unknown')

    def test_batch_must_belong_to_dense_frame(self):
        args = dict(ranges=[])
        raw = event('read_memory_batch', args, dict(boundary={'stop_epoch': 'f1#s3'}))
        journal = audit.Journal(BytesIO(raw), 'graph')
        journal.boundary = {'stop_epoch': 'f1#s2'}
        with self.assertRaisesRegex(ValueError, 'snapshot boundary'):
            journal('read_memory_batch', args)

    def test_request_order_failures_and_truncation(self):
        for raw in (b'', event('step', {}, {}), event('bootstrap', {'extra': 1}, {}),
                    event('bootstrap', {}, {}, True)):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                audit.Journal(BytesIO(raw), 'graph')('bootstrap', {})

    def test_exact_cross_ack(self):
        args = dict(operation='set_input', arguments=dict(buttons=['cross']))
        for mask in ('0x0000', '0x0001', '0x4000'):
            raw = event('debug', args, dict(applied_mask=mask))
            journal = audit.Journal(BytesIO(raw), 'graph')
            if mask == '0x4000':
                self.assertEqual(journal('debug', args)['applied_mask'], mask)
            else:
                with self.assertRaisesRegex(ValueError, 'controller mask'):
                    journal('debug', args)

    def test_partial_step(self):
        args = dict(unit='frames', count=1)
        raw = event('step', args, dict(advances=[]))
        with self.assertRaisesRegex(ValueError, 'advance'):
            audit.Journal(BytesIO(raw), 'graph')('step', args)

    def test_owner_and_stop(self):
        status = dict(native_control=dict(valid=True, parked=True, completed_frames=0),
                      capability_revision='r', frame=0, state='frozen')
        frozen = event('status', {}, status)
        stop = event('stop', dict(launch_id='a'), dict(launch_id='a', stopped=True))
        with patch.object(audit.session, '_binding', return_value=dict(launch='a')):
            for tail in (stop, stop + frozen, b''):
                raw = frozen + tail
                journal = audit.Journal(BytesIO(raw), 'graph')
                journal.owner = dict(launch='a')
                journal.revision = 'r'
                if tail == stop:
                    self.assertEqual(journal.finish(), dict(commands=2, sha256=sha256(raw).hexdigest()))
                else:
                    with self.assertRaises(ValueError):
                        journal.finish()
        with patch.object(audit.session, '_binding', side_effect=[dict(launch='a'), dict(launch='b')]):
            journal = audit.Journal(BytesIO(frozen*2), 'graph')
            journal('status', {})
            with self.assertRaisesRegex(ValueError, 'frozen stop'):
                journal('status', {})

    def test_endpoint_image_and_epoch(self):
        windows = []
        digest = sha256()
        for name, addr, size in audit.frame_scan.WINDOWS:
            value = sha256(name.encode()).hexdigest()
            windows.append(dict(memory_type=name, address=addr, length=size, sha256=value))
            digest.update(f'{name}:{addr}:{size}:'.encode() + bytes.fromhex(value))
        boundary = dict(runtime_generation='a', clocks=[dict(domain='mednafen.frame', value=1)],
                        stop_epoch='f1#s2', memory_mapping_epoch='f1#s2')
        image = dict(width=1, height=1, rgb='a'*64)
        data = dict(frame=1, state='frozen', windows=windows, memory_bytes=audit.frame_scan.SIZE,
                    memory_sha256=digest.hexdigest(), image=image, boundary=boundary)
        last = dict(frame=1, mem=digest.hexdigest(), epoch='f1#s2', image=image)
        audit.check_dense(data, 'a', last)
        for change in (dict(image=dict(image, rgb='b'*64)), dict(epoch='f1#s3'), dict(mem='a'*64)):
            with self.assertRaisesRegex(ValueError, 'final frame drift'):
                audit.check_dense(data, 'a', last | change)
        windows[2]['sha256'] = 'a'*64
        with self.assertRaisesRegex(ValueError, 'memory digest'):
            audit.check_dense(data, 'a', last)
