"""Minimal stdio MCP client for emucap-mcp (newline-delimited JSON-RPC)."""
import json
import os
import subprocess
import threading
import time
import queue


class Mcp:
    def __init__(self, binary, env, log_dir):
        os.makedirs(log_dir, exist_ok=True)
        self.log_dir = log_dir
        self.stderr = open(os.path.join(log_dir, 'mcp-stderr.log'), 'ab')
        self.proc = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self.stderr, env=env, cwd=log_dir)
        self.q = queue.Queue()
        self.next_id = 1
        self.rows = []
        threading.Thread(target=self._reader, daemon=True).start()
        self._rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                 'clientInfo': {'name': 'helworks-consoles', 'version': '0'}})
        self._send({'jsonrpc': '2.0', 'method': 'notifications/initialized'})

    def _reader(self):
        for line in self.proc.stdout:
            try:
                self.q.put(json.loads(line))
            except Exception:
                pass
        self.q.put(None)

    def _send(self, obj):
        self.proc.stdin.write((json.dumps(obj) + '\n').encode())
        self.proc.stdin.flush()

    def _rpc(self, method, params, timeout=600):
        rid = self.next_id
        self.next_id += 1
        self._send({'jsonrpc': '2.0', 'id': rid, 'method': method, 'params': params})
        end = time.time() + timeout
        while True:
            msg = self.q.get(timeout=max(1, end - time.time()))
            if msg is None:
                raise RuntimeError('emucap-mcp exited')
            if msg.get('id') == rid:
                return msg

    def call(self, name, args=None, ok=True, timeout=600):
        t0 = time.time()
        resp = self._rpc('tools/call', {'name': name, 'arguments': args or {}}, timeout)
        dt = time.time() - t0
        res = resp.get('result', {})
        failed = bool(resp.get('error') or res.get('isError'))
        content = res.get('structuredContent')
        if content is None:
            texts = [c.get('text') for c in res.get('content', []) if c.get('type') == 'text']
            content = texts[0] if texts else resp
            try:
                content = json.loads(content)
            except Exception:
                pass
        text = json.dumps(content)
        row = {'tool': name, 'args': args if len(json.dumps(args)) < 4000 else '<large>', 'seconds': round(dt, 3),
               'failed': failed, 'response': content if len(text) < 8000 else f'<{len(text)} chars>'}
        self.rows.append(row)
        with open(os.path.join(self.log_dir, 'requests.jsonl'), 'a') as f:
            f.write(json.dumps(row) + '\n')
        if name not in ('read_memory_batch', 'read_memory', 'get_state') or failed:
            print(f'[{dt:7.2f}s] {name} {json.dumps(args)[:160] if args else ""} -> {"FAIL" if failed else "ok"}', flush=True)
        if ok and failed:
            raise RuntimeError(f'{name} failed: {json.dumps(content)[:3000]}')
        return content, failed, dt

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=20)
        except Exception:
            self.proc.kill()
