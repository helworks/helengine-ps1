"""Capture the current, audited PS1 CLI build for a resident-only gameplay session."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import xml.etree.ElementTree as ET

from replay_native import check, entries, sha
from storage_paths import leased_root

SCRIPTS = ('build-scene-modules.py', 'scene_module_native_kernel.py', 'scene_module_toolchain.py',
           'pack-scene-module.py', 'pack-scene-module-disc.py', 'embed-authored-assets.py',
           'write-scene-module-metadata.py', 'check-retail-memory.py')
UNITS = ('HarnessSceneComponent.hpp','HarnessSceneComponent.cpp','HarnessState.hpp','HarnessState.cpp')


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def file_hash(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def profile_path(name):
    check(re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}',name), 'invalid profile name')
    check(Path.cwd().name == 'helengine-ps1', 'run from the PS1 checkout')
    root = Path.cwd().parent/'builds/helengine-ps1/gameplay-profiles'
    path = root/name
    check(path.resolve() == path, 'unexpected profile link')
    return path


def add_file(tar, root, name, target, expected):
    path = root/name
    check(path.resolve(strict=True) == path.absolute(), 'linked input ' + name)
    info = tar.gettarinfo(str(path), arcname=target)
    check(info.isfile() and info.name == target, 'not a regular file ' + name)
    data = path.read_bytes()
    check(sha(data) == expected, 'input changed since CLI build: ' + name)
    tar.addfile(info, io.BytesIO(data))


def select_inputs(manifest):
    check(manifest['configuration'] == 'Release' and not manifest.get('cpu_profile') and
          manifest['scene_modules'] and not manifest.get('external_hvid') and not manifest.get('hvid_root'),
          'only Release builds without external video are supported')
    receipt = manifest['scene_module_validation']
    check(manifest.get('ram_mib', 2) == 2 and receipt.get('ramMiB', 2) == 2
          and receipt['heapCeiling'] == 0x801f0000, 'expected a retail 2 MiB PS1 profile')
    check(receipt['passed'] and not receipt['slots'] and receipt['sceneCount'] == 1 and
          not receipt.get('externalHvid', {}).get('files'), 'resident-only gameplay required')
    sources = entries(manifest, 'source_inputs')
    selected = {n: h for n,h in sources.items() if n.startswith(('src/','third_party/','linker/'))
                and '__pycache__' not in Path(n).parts}
    for n in ('Makefile','toolchain.lock.json', *('scripts/'+s for s in SCRIPTS)):
        selected[n] = sources[n]
    copied = entries(manifest, 'copied_inputs')
    for n in copied:
        check(n.startswith(('authored-content/','generated-core/')) or
              n in ('scene-modules/partition-plan.json','authored-declarations.json'), 'unexpected input ' + n)
    check(not any(n.lower().endswith('.hvid') for n in (*selected,*copied)), 'video outside profile')
    return selected, copied


def archive_current(work, result, manifest, destination, source_snapshot=None):
    sources, copied = select_inputs(manifest)
    cache = work/'native-objects/objects'
    objects = result['objects']['native-objects/objects']
    native = work/'native'
    if source_snapshot:
        source_snapshot = source_snapshot.resolve(strict=True)
        check(source_snapshot.is_relative_to(leased_root()), 'snapshot must be within the active lease')
    with tarfile.open(destination,'x') as tar:
        for name,h in sorted(sources.items()):
            root = source_snapshot if source_snapshot and not name.startswith('third_party/') else Path.cwd()
            add_file(tar, root, name, 'work/'+name, h)
        for name,h in sorted(copied.items()):
            add_file(tar, native, name, 'work/'+name, h)
        for suffix in ('cpp','hpp'):
            name = 'scene-modules/metadata/ps1_scene_module_metadata.' + suffix
            add_file(tar, native, name, 'work/'+name, file_hash(native/name))
        for path in sorted(cache.rglob('*')):
            if path.suffix not in ('.a','.dep','.o') or not path.is_file():
                continue
            name = path.relative_to(cache).as_posix()
            expected = objects[name][1] if path.suffix == '.o' else file_hash(path)
            add_file(tar, cache, name, 'nativecache/objects/'+name, expected)
    return {name:copied['generated-core/'+name] for name in UNITS}


def save_project(work, folder, result, manifest):
    project = Path(manifest['scene_module_plan']).parents[2]/'build-graph/code-projects/Harness/Harness.csproj'
    check(project.resolve(strict=True).is_relative_to(work), 'unexpected project root')
    tree = ET.parse(project)
    references = folder/'references'
    references.mkdir()
    for ref in tree.findall('ItemGroup/Reference'):
        path = Path(ref.attrib['HintPath'])
        check(path.suffix == '.dll' and path.is_file(), 'missing managed reference')
        stored = references/path.name
        if stored.exists():
            check(file_hash(stored) == file_hash(path), 'conflicting assembly references for ' + path.name)
        else:
            with stored.open('xb') as dest:
                dest.write(path.read_bytes())
        ref.set('HintPath', path.name)
    for group in tree.findall('ItemGroup'):
        if group.find('Compile') is not None:
            group.clear()
            ET.SubElement(group,'Compile',Include='GlobalUsings.g.cs')
    tree.find('./PropertyGroup/BaseIntermediateOutputPath').text = 'obj/'
    tree.write(folder/'Harness.csproj', encoding='utf-8')
    shutil.copyfile(project.with_name('GlobalUsings.g.cs'), folder/'GlobalUsings.g.cs')
    for name in ('HarnessSceneComponent.cs','HarnessState.cs'):
        rel = 'codebase/Harness/'+name
        data = (work/'game/assets'/rel).read_bytes()
        check(sha(data) == result['source']['sha256'][rel], 'source changed during export')
        (folder/name).write_bytes(data)


def capture(work, name, label, source_snapshot=None):
    from audit_iteration import scan
    work = work.resolve(strict=True)
    check(work.is_relative_to(leased_root()), 'capture requires a build under the active lease')
    check(re.fullmatch('[A-Za-z0-9_-]+',label), 'invalid run label')
    target = profile_path(name)
    check(not target.exists(),'profile exists, use another name')
    result = scan(work, 'A', timings=True)
    manifest = read_json(work/'native/manifest.json')
    check(Path(manifest['build_directory']).resolve() == work/'native', 'wrong build root')
    image = read_json(Path('toolchain.lock.json'))['image']['reference']
    check('@sha256:' in image and image == manifest['docker_image'], 'image mismatch')
    tool = Path.cwd().parent/'builds/helengine-ps1/code-iteration/managed/bin/helengine.buildcli/debug/codegen/codegen.dll'
    engine = Path.cwd().parent/'helengine'
    revision = lambda folder: subprocess.check_output(['git','-C',folder,'rev-parse','HEAD'],text=True).strip()
    check(manifest['source']['revision'] == revision(Path.cwd()), 'checkout changed since build')
    with tempfile.TemporaryDirectory(dir=leased_root(), prefix='export-') as scratch:
        stage = Path(scratch)/name
        stage.mkdir()
        save_project(work, stage, result, manifest)
        units = archive_current(work,result,manifest,stage/'inputs.tar',source_snapshot)
        for artifact in result['media']:
            shutil.copyfile(work/'package'/artifact,stage/artifact)
        config = dict(schema=1, name=name, cliMs=int((work/(label+'.ms')).read_text()), image=image,
                      engineRevision=revision(engine), platformSource=manifest['source'], generated=units,
                      converterSha256=file_hash(tool), objects=len(result['objects']['native-objects/objects']),
                      objectCounts={k:len(v) for k,v in result['objects'].items()},
                      evidence={k:v for k,v in result.items() if k not in ('workRoot','objects')},
                      files={p.relative_to(stage).as_posix():file_hash(p) for p in sorted(stage.rglob('*')) if p.is_file()})
        check(all(config['files'][n] == h for n,h in result['media'].items()), 'artifact changed during capture')
        (stage/'profile.json').write_text(json.dumps(config,indent=2)+'\n',encoding='utf8')
        target.parent.mkdir(parents=True,exist_ok=True)
        stage.rename(target)
    print(target)


def open_profile(name):
    root = profile_path(name)
    config = read_json(root/'profile.json')
    check(config['schema'] == 1 and config['name'] == name and config['objects'] > 0, 'invalid profile')
    check(config['image'] == read_json(Path('toolchain.lock.json'))['image']['reference']
          and '@sha256:' in config['image'], 'toolchain changed')
    actual = {}
    for path in sorted(root.rglob('*')):
        check(path.resolve() == path, 'linked profile member')
        if path.is_file() and path != root/'profile.json':
            actual[path.relative_to(root).as_posix()] = file_hash(path)
    check(actual == config['files'], 'profile drift, capture the current CLI build again')
    return root, config


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('name')
    parser.add_argument('--label',default='freshA')
    parser.add_argument('--source-snapshot', type=Path, help='Read the same hashed inputs from a leased snapshot')
    args = parser.parse_args()
    capture(args.work,args.name,args.label,args.source_snapshot)
