"""Compile the renderer's actual route predicate against geometric scale regressions."""
import argparse,pathlib,subprocess
p=argparse.ArgumentParser();p.add_argument('--repository',type=pathlib.Path,default=pathlib.Path(__file__).resolve().parents[2]);p.add_argument('--output-dir',type=pathlib.Path,required=True);p.add_argument('--cxx',default='g++');a=p.parse_args()
s=(a.repository/'src/platform/ps1/rendering/Ps1RasterRenderer.cpp').read_text();start=s.index('        bool safe =',s.index('bool Ps1RasterRenderer::QueueAuthoredMesh('));end=s.index('        if (safe) {',start);fragment=s[start:end]
# Keep the complete production predicate, including all per-vertex bounds, rather than copying it.
assert fragment.count('bool safe =')==1 and 'Ps1CameraClip::Inside' in fragment and 'v.Z <= 32760' in fragment
assert len(fragment)<1500
out=a.output_dir;out.mkdir(parents=True,exist_ok=True);(out/'authored-route.inc').write_text(fragment)
exe=out/'Ps1DeferredScaleRouteTests';subprocess.run([a.cxx,'-std=c++20','-Wall','-Wextra','-Werror','-I'+str(out),'-I'+str(a.repository/'src'),str(a.repository/'tests/host/Ps1DeferredScaleRouteTests.cpp'),'-o',str(exe)],check=True);subprocess.run([str(exe)],check=True)
