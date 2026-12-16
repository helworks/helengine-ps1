"""Verify one PS1 Code run, build its private bundle and optionally stage five public files."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess

import audit_route
import encode_proof as video
import proof_timeline as proof
from encode_proof import digest, plain, require

POLICY = Path(__file__).with_name('policy-v1.json')
PAIR = proof.SITE.parent / 'builds/helengine-ps1/menu-route-20261216'
TOTAL = proof.FRAMES * len(proof.LABELS)
# Visual review of the unscaled F3300 frames, indexed by the guest RGB24 digest.
# Recheck the displayed digits before reusing these captions with any other image.
DISPLAY = {
    'c3c040f7664941d7f5794515a809b58a6ed62ef5f379787123a2b45e4165294f': (43,130),
    'c3f4f87f6018228d2f1bffbbb62dd6acfafb9cdf18c882ae530d4cb23d9e61dc': (39,196),
}


def visible_results(summary):
    values = []
    for rgb,tick,value,gain in zip(summary['finalRGB'],summary['ticks'],summary['results'],(3,5),strict=True):
        require(rgb in DISPLAY,'unreviewed final image')
        updates,shown = DISPLAY[rgb]
        require(updates+2==tick and shown==updates*gain+1 and value==tick*gain+1,'unexpected HUD')
        values.append(shown)
    return values


def load(path):
    plain(path)
    return json.loads(path.read_bytes())


def write(folder, name, value):
    path = folder/name
    data = (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    with path.open('xb') as output:
        output.write(data)
    return dict(path=name, sha256=sha256(data).hexdigest())


def copy_clips(source, dest, clips):
    for ref, (name, _, _) in zip(clips, video.CLIPS, strict=True):
        require(ref['path'] == name, 'unexpected clip name')
        plain(source/name)
        with (source/name).open('rb') as src, (dest/name).open('xb') as dst:
            shutil.copyfileobj(src, dst)
        require(digest(dest/name) == ref['sha256'], 'clip copy mismatch')


def verify_sequence(path, audit):
    """Join the ordered encoder inventory to the audited screenshot receipts."""
    with path.open('rb') as stream:
        index = 0
        for label in proof.LABELS:
            hashes = sha256()
            for frame in range(1, proof.FRAMES + 1):
                row = json.loads(next(stream, b'null'))
                require(row and row['pts'] == row['index'] == index and row['passage'] == label
                        and row['frame'] == frame and row['path'] == f'frames/{label}/{frame:06}.png',
                        'encoder frame order')
                value = bytes.fromhex(row['pngSha256'])
                require(len(value) == 32, 'bad PNG digest')
                hashes.update(value)
                index += 1
            info = audit['journals'][label]
            require(info['screenshots'] == proof.FRAMES and info['pngSequenceSha256'] == hashes.hexdigest(),
                    'encoder used different screenshots')
        require(not stream.read(), 'extra encoded frames')


def verify_video(folder, audit):
    plain(folder, True)
    data = load(folder/'encode.json')
    require(data['passes'] == list(proof.LABELS) and data['framesPerPass'] == proof.FRAMES
            and data['frames'] == TOTAL and data['timeBase'] == '1/60'
            and data['clipWindow'] == dict(startS=0, endS=proof.DURATION), 'wrong capture interval')
    plain(folder/'frames.jsonl')
    require(data['frameLog'] == dict(path='frames.jsonl', sha256=digest(folder/'frames.jsonl')),
            'wrong frame log')
    verify_sequence(folder/'frames.jsonl', audit)
    plain(folder/'master.mp4')
    require(video.inspect(folder/'master.mp4', 'h264', 'avc1', TOTAL) == data['master'], 'wrong master')
    for (name, codec, tag), ref in zip(video.CLIPS, data['clips'], strict=True):
        path = folder/name
        plain(path)
        require(path.stat().st_size <= video.LIMIT and video.inspect(path, codec, tag, TOTAL) == ref,
                'wrong public clip')
    return data


def verify_capture(folder, pair, journal, audit_file):
    from audit_events import verify_events

    start = load(folder/'start.json')
    require(start['policySha256'] == digest(POLICY) and start['manifestSha256'] == audit_route.MENU,
            'wrong policy or media pair')
    summary = load(audit_file)
    # The driver's in-memory identity probes have integer frame keys.
    replay = audit_route.audit(folder, pair, journal, video=True)
    require(summary['menu'] and summary['stdio'] and summary['manifest'] == start['manifestSha256']
            and summary == json.loads(json.dumps(replay)), 'private audit mismatch')
    binding = verify_events(folder, pair, journal)
    require(binding['eventsSha256'] == digest(folder/'events.jsonl'), 'event audit mismatch')
    replies = [json.loads(line)['result'] for line in journal.read_bytes().splitlines()]
    launches = dict(zip(proof.LABELS, (replies[i]['structuredContent'] for i in (2, 12, 13, 14)), strict=True))
    with (folder/'events.jsonl').open('rb') as stream:
        for line in stream:
            raw = json.loads(line)['raw']
            launch = launches[raw['label']]
            require(raw['generation'] == launch['generation'] and raw['cueGraph'] == launch['cueGraph']
                    and (raw['recordingId'] == launch['recording_id']
                         or (raw['label'] == 'A1' and raw['recordingId'] is None)), 'unbound observation')
    a, b = launches['A1']['cueGraph'], launches['B1']['cueGraph']
    subject = dict(adapter='mednafen', emulatorSha256=audit_route.BINARY,
                   emulatorProvenance=audit_route.PINS[0], bios='OpenBIOS', biosSha256=audit_route.FIRMWARE,
                   serverSha256=audit_route.MCP, contentSha256=a, contentBSha256=b,
                   contentName='PS1 Demo Disc menu and Code Iteration, MODE2/2352 A and B',
                   pairSha256=start['manifestSha256'],
                   renderer='Mednafen RGB24, resized to 320x240 with Lanczos',
                   input='Digital pad 0, two Cross holds of 18 frames per launch',
                   clock='Guest frames 1 through 3300 at 60 fps per launch, A1 A2 B1 B2, no audio')
    return start, summary, binding, subject


def captions(summary):
    """Describe observed frames without adding inferred steps or checks."""
    result = []
    visible = visible_results(summary)
    for label in proof.LABELS:
        def add(frame, pt, en, es):
            result.append(dict(t=proof.guest_time(label,frame), pt=f'{label} · {pt}',
                               en=f'{label} · {en}', es=f'{label} · {es}'))
        if label == 'A1':
            add(1, 'Início da gravação no disco A', 'Recording starts on disc A',
                'Comienza la grabación en el disco A')
        else:
            disc = label[0]
            add(1, f'Nova partida no disco {disc} com as entradas gravadas',
                f'Cold start on disc {disc} with the recorded inputs',
                f'Nuevo arranque con el disco {disc} y las entradas grabadas')
        for frame, item in ((2701, 'Rendering'), (2801, 'Code Iteration')):
            add(frame, f'Cross por 18 quadros no menu · {item}',
                f'Cross held for 18 frames in the menu · {item}',
                f'Cross durante 18 cuadros en el menú · {item}')
        if label.startswith('B'):
            for key, pt, en, es in (
                ('memory','memória','memory','memoria'),
                ('registers','registradores','registers','registros'),
                ('image','imagem','image','imagen'),
            ):
                frame = summary['first'][key]
                if frame is not None:
                    add(frame, f'F{frame} · Primeira diferença de {pt} em relação a A',
                        f'F{frame} · First {en} difference from A',
                        f'F{frame} · Primera diferencia de {es} respecto a A')
        index = int(label.startswith('B'))
        shown,ram = visible[index],summary['results'][index]
        add(3240, f'Em F3300 a imagem mostra {shown} e o texto do HUD em RAM já indica {ram}',
            f'At F3300 the display shows {shown} and the HUD text in RAM already reads {ram}',
            f'En F3300 la imagen muestra {shown} y el texto del HUD en RAM ya indica {ram}')
    return sorted(result, key=lambda item: item['t'])


def public_documents(run, manifest, timeline, summary):
    """Follow the site's PS1 timelineSeek presentation format. Keep raw evidence private."""
    count = len(proof.receipt_checks(run))
    receipt = dict(platform='ps1', feature='codeRerun', runId=run['runId'], singleRun=True,
                   passed=count, total=count, fullReceiptSha256=manifest['receipt']['sha256'])
    qualification = dict(receipt, clipWindow=manifest['clipWindow'], policyId=run['criteria']['id'],
                         policySha256=digest(POLICY), runTimelineSha256=manifest['runTimeline']['sha256'],
                         masterSha256=run['master']['sha256'], logsSha256=[r['sha256'] for r in run['logs']],
                         preservation='The master, private journals, full timeline and receipt are retained separately.')
    a, b = summary['results']
    shown_a,shown_b = visible_results(summary)
    first = summary['first']['image']
    pt = (f'Uma gravação e três reexecuções desde o boot. Com os mesmos comandos no menu, '
          f'o resultado em RAM chega a {a} em A e {b} em B. A primeira diferença de imagem aparece no quadro {first}. '
          f'Em F3300 a tela mostra {shown_a} e {shown_b}, duas atualizações atrás do texto do HUD em RAM. '
          'O vídeo segue os quadros do PS1 a 60 fps, sem áudio.')
    en = (f'One recording and three cold replays. With the same menu inputs, the result in RAM reaches {a} '
          f'on A and {b} on B. The first image difference occurs at frame {first}. '
          f'At F3300 the display shows {shown_a} and {shown_b}, two updates behind the HUD text in RAM. '
          'The silent video follows PS1 frames at 60 fps.')
    es = (f'Una grabación y tres repeticiones desde el arranque. Con las mismas entradas en el menú, '
          f'el resultado en RAM llega a {a} en A y {b} en B. La primera diferencia de imagen aparece en el cuadro '
          f'{first}. En F3300 la imagen muestra {shown_a} y {shown_b}, dos actualizaciones por detrás del texto '
          'del HUD en RAM. El vídeo sigue los cuadros de PS1 a 60 fps, sin audio.')
    receipt.update(date=run['recordedUtc'][:10], summary=pt, summaryEn=en, summaryEs=es,
                   evidencePreservation=qualification['preservation'])
    public = {k: manifest[k] for k in ('platform','feature','timelineSource','video','videoFallback',
                                      'clips','recordedUtc','subject','bytes','fallbackBytes','sha256',
                                      'fallbackSha256')}
    events = timeline['events']
    public.update(qualification=qualification, caption=pt, captionEn=en, captionEs=es, captions=captions(summary),
                  sourceEvents=[e['sourceEventId'] for e in events],
                  inWindowChecks=[e['checkId'] for e in events if e['type'] == 'check'])
    player = {k: timeline[k] for k in ('format','platform','feature','video','recordedUtc','subject',
                                      'start','completeness','completenessNote','source')}
    player['events'] = [{k: v for k, v in e.items() if k not in ('sourceEventId','checkId')} for e in events]
    docs = dict(receipt=receipt, manifest=public, timeline=player)
    require(not re.search(r'(?i)([a-z]:[/\\]|/mnt/|/home/|/users/|sweet-temp|launch-|file://)',
                          json.dumps(docs, ensure_ascii=False)), 'private identifier or path in presentation')
    return docs


def validate_public(site, timeline):
    script = """
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';
const {validate} = await import(pathToFileURL(process.argv[2]));
const errors = validate(JSON.parse(fs.readFileSync(0,'utf8')), 'codeRerun', 'ps1');
if (errors.length) throw Error(JSON.stringify(errors));
"""
    # argv[1] must not be the imported file or the module runs its site-wide CLI.
    subprocess.run(['node', '--input-type=module', '-e', script, 'validate-public',
                    str(site/'tools/make-proof-timelines.mjs')], check=True,
                   input=json.dumps(timeline).encode(), capture_output=True)


def package(run_dir, audit, journal, export=None, site=proof.SITE, pair=PAIR):
    root = run_dir.resolve(strict=True)
    site = site.resolve(strict=True)
    out = root/'bundle'
    for target in (out, export):
        if target is not None:
            require(not target.exists() and not target.is_symlink()
                    and not target.resolve().is_relative_to(site)
                    and not target.resolve().is_relative_to(proof.SITE.resolve()),
                    'use a new staging directory outside the website')
    start, summary, binding, subject = verify_capture(root, pair, journal, audit)
    media = verify_video(root/'video', summary)
    master = dict(media['master'], path='../video/master.mp4')
    logs = [dict(path='../events.jsonl', sha256=binding['eventsSha256'])]
    out.mkdir(mode=0o700)
    run = proof.build_run(run_id=start['runId'], recorded_utc=start['recordedUtc'], subject=subject,
                          master=master, logs=logs, base_dir=out, policy=load(POLICY),
                          start=dict(frame=0, state='frozen'))
    checks = proof.receipt_checks(run)
    require(len(checks) == binding['checks'] and len(run['events']) == binding['events'], 'event counts')
    common = {k: run[k] for k in ('runId','platform','feature','subject','master','logs')}
    common.update(singleRun=True, runTimeline=write(out, 'run-timeline.json', run))
    receipt = dict(common, format='helworks-proof-receipt/1', criteria=run['criteria'], checks=checks,
                   captureVerified=True, policySha256=start['policySha256'], startSha256=digest(root/'start.json'),
                   auditSha256=digest(audit), journalSha256=digest(journal), recordingSha256=summary['recording'],
                   encodeSha256=digest(root/'video/encode.json'), frameLogSha256=media['frameLog']['sha256'])
    copy_clips(root/'video', out, media['clips'])
    manifest = dict(common, receipt=write(out, 'receipt-full.json', receipt), recordedUtc=run['recordedUtc'],
                    timelineSource='recording', clips=media['clips'], clipWindow=media['clipWindow'],
                    video='clip.mp4', videoFallback='clip-h264.mp4',
                    bytes=(out/'clip.mp4').stat().st_size, fallbackBytes=(out/'clip-h264.mp4').stat().st_size,
                    sha256=media['clips'][0]['sha256'], fallbackSha256=media['clips'][1]['sha256'])
    write(out, 'manifest.json', manifest)
    projected = proof.project(out/'manifest.json', POLICY, site)
    write(out, 'timeline.json', projected)
    if export is not None:
        docs = public_documents(run, manifest, projected, summary)
        validate_public(site, docs['timeline'])
        export.mkdir(mode=0o700)
        copy_clips(out, export, media['clips'])
        for key, value in docs.items():
            write(export, key+'.json', value)
    return dict(runId=run['runId'], fullApproval=True, checks=len(checks), exported=export is not None,
                receiptSha256=manifest['receipt']['sha256'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('run-dir', 'audit', 'journal'):
        parser.add_argument('--'+option, required=True, type=Path)
    parser.add_argument('--export', type=Path)
    parser.add_argument('--site', type=Path, default=proof.SITE)
    parser.add_argument('--pair', type=Path, default=PAIR)
    print(json.dumps(package(**vars(parser.parse_args())), indent=2))
