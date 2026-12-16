"""Apply to an isolated, already patched PS1 core before compiling. Never edits the normal build."""
import argparse
from hashlib import sha256
from pathlib import Path

import apply_trace
from execution import apply_execution

BASE = 'e15e49634da5f7934b93444f3b3e6b097250a3818ce13631548130912ba56cba'
END = '''void GPU_ResetTS(void)
{
 lastts = 0;
 // Close at the requested cold-frame boundary, before MCP can terminate
 // the parked process without calling GPU_Kill or running atexit handlers.
 if(gpu_trace.out)
 {
  const char* end = std::getenv("HELWORKS_PS1_GPU_FRAMES");
  if(end && *end && std::strlen(end) <= 10 && !end[std::strspn(end, "0123456789")] &&
     std::strtoull(end, nullptr, 10) == gpu_trace.frames)
  {
   finish_draw_trace();
   finish_gpu_trace();
  }
 }
}'''


def derived(parent, schema, files):
    digest = sha256(schema.encode('ascii') + b'\0' + bytes.fromhex(parent))
    for path in files:
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def prepare(core, mode):
    psx = core/'src/psx'
    gpu = psx/'gpu.cpp'
    apply_trace.instrument(core)
    pin = derived(BASE, 'helworks.ps1.gpu.v1', [gpu, psx/'helworks_gpu_trace.h'])
    if mode != 'trace':
        apply_execution.instrument(core)
        pin = derived(pin, 'helworks.ps1.gpu.dispatch.v1', [gpu, psx/'helworks_gpu_execution.h'])
    if mode in ('window', 'warm', 'warmcd'):
        text = gpu.read_text(encoding='utf8')
        old = 'void GPU_ResetTS(void)\n{\n lastts = 0;\n}'
        if text.count(old) != 1:
            raise ValueError('unexpected GPU frame boundary')
        gpu.write_bytes(text.replace(old, END).encode())
        pin = derived(pin, 'helworks.ps1.gpu.window.v1', [gpu])
    if mode in ('warm', 'warmcd'):
        import warm
        if pin != warm.WINDOW:
            raise ValueError('wrong window base')
        pin = derived(pin, 'helworks.ps1.gpu.warm.v1', warm.instrument(psx))
    if mode == 'warmcd':
        import cd_pause
        if pin != cd_pause.WARM:
            raise ValueError('wrong warm base')
        pin = derived(pin, 'helworks.ps1.gpu.warmcd.v1', cd_pause.instrument(psx))
    return pin


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('core', type=Path)
    cli.add_argument('mode', choices=['trace','dispatch','window','warm','warmcd'])
    cli.add_argument('--mcp-source', type=Path, help='separate copy with the hardware profile applied')
    args = cli.parse_args()
    pin = prepare(args.core, args.mode)
    files = [args.core/'src/drivers/emucap_build.h']
    if args.mcp_source:
        files.append(args.mcp_source/'src/launch/psx_profile.rs')
    for file in files:
        if file.is_symlink() or file.stat().st_nlink != 1 or file.read_bytes().count(BASE.encode()) != 1:
            cli.error(f'expected independent source with base pin in {file}')
    for file in files:
        file.write_bytes(file.read_bytes().replace(BASE.encode(), pin.encode()))
    print(pin)
