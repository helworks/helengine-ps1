"""Instrument a separate cold-run tracer with delayed CPU acceleration."""
from hashlib import sha256

WINDOW = '80b3f02169e2fc474381827d8e4b27d344a6d77af6d55cf29f31da364b901298'
CPU = '7cdca58504d70b2a348ea748c7eb6d437ed2d82b3f332717d37ca824c2799cf9'
GPU = '9edce7e0f1ee139221ab596e65ca0ef4210dd9ed808bfa90636bfec2e49c9617'

CONFIG = r'''
// This diagnostic only supports cold, forward execution. Keep the phase
// untouched until the first accelerated instruction of frame N+1.
bool helworks_stock_issue = true;
unsigned long long helworks_stock_slots = 0, helworks_fast_slots = 0;
static unsigned helworks_after = 0;
static char helworks_schedule[96];
static bool helworks_schedule_init(const PSXProfile& active, const char* token)
{
 const char* delay = std::getenv("HELWORKS_PS1_GPU_CPU_AFTER");
 if(!token || active.percent <= 100 || !delay || *delay < '1' || *delay > '9' ||
    std::strlen(delay) > 7 || delay[std::strspn(delay, "0123456789")])
  return false;
 helworks_after = unsigned(std::strtoul(delay, nullptr, 10));
 helworks_stock_issue = true;
 helworks_stock_slots = helworks_fast_slots = 0;
 const int n = std::snprintf(helworks_schedule, sizeof(helworks_schedule),
                             "%s:after=%u", token, helworks_after);
 return n > 0 && unsigned(n) < sizeof(helworks_schedule);
}
'''


def edit(path, *changes):
    text = path.read_bytes().decode()
    for old, new in changes:
        if text.count(old) != 1:
            raise ValueError(f'unexpected warm source {path.name} at {old!r}')
        text = text.replace(old, new)
    path.write_bytes(text.encode())


def instrument(psx):
    cpu, gpu, trace, draw = files = [psx/name for name in (
        'cpu.cpp', 'gpu.cpp', 'helworks_gpu_trace.h', 'helworks_gpu_execution.h')]
    if any(f.is_symlink() or f.stat().st_nlink != 1 for f in files):
        raise ValueError('expected independent warm sources')
    if [sha256(f.read_bytes()).hexdigest() for f in (cpu, gpu)] != [CPU, GPU]:
        raise ValueError('expected window CPU and GPU')
    edit(cpu, ('namespace MDFN_IEN_PSX\n{', '''namespace MDFN_IEN_PSX
{
extern bool helworks_stock_issue;
extern unsigned long long helworks_stock_slots, helworks_fast_slots;'''),
         ('timestamp += EmucapProfile.IssueTicks();', '''if(helworks_stock_issue)
    {
     ++helworks_stock_slots;
     ++timestamp;
    }
    else
    {
     ++helworks_fast_slots;
     timestamp += EmucapProfile.IssueTicks();
    }'''))
    edit(trace, ('namespace MDFN_IEN_PSX {', 'namespace MDFN_IEN_PSX {' + CONFIG),
         ('limit = unsigned(std::strtoul(cap, nullptr, 10));',
          '''if (!helworks_schedule_init(active, token)) return fail();
        limit = unsigned(std::strtoul(cap, nullptr, 10));'''),
         ('active.enabled ? token : "null"', 'helworks_schedule'),
         ('if (!out) return;\n        const int n =', '''if (!out) return;
        if (!helworks_stock_slots || !helworks_fast_slots || frames <= helworks_after)
            return fail();
        const int n ='''))
    edit(draw, ('*quote ? profile : "null"', 'helworks_schedule'))
    edit(gpu, (' gpu_trace.start_frame();', ''' gpu_trace.start_frame();
 helworks_stock_issue = gpu_trace.frames <= helworks_after;'''))
    return files
