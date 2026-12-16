"""Synthetic private journal records only. These tests never open a guest."""
from hashlib import sha256
from io import BytesIO
from unittest import TestCase
from unittest.mock import Mock, patch

import audit_route as audit


def event(tool, args, response, failed=False):
    return audit.encode(dict(tool=tool, args=args, response=response, failed=failed)) + b'\n'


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
