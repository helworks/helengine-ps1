"""Compare a newly audited CLI build and a separately compiled gameplay step."""
import argparse
import json
from pathlib import Path

from audit_iteration import scan
from build_profile import UNITS, file_hash, open_profile, read_json, select_inputs
from gameplay_session import MEDIA, NAMES, PLAYABLE, check, verify_media
from storage_paths import leased_root


def compare(work, name, version, step):
    work = work.resolve(strict=True)
    check(work.is_relative_to(leased_root()), 'expected CLI work under the active lease')
    _, profile = open_profile(name)
    manifest = read_json(work/'native/manifest.json')
    select_inputs(manifest)
    check(manifest['docker_image'] == profile['image'], 'different toolchain')
    record = scan(work,version,timings=True)
    receipt = read_json(step/'iteration.json')
    check(receipt['buildProfile'] == name and receipt['qualification'] is False, 'wrong session')
    for component in NAMES:
        expected = record['source']['sha256']['codebase/Harness/'+component]
        check(file_hash(step/component) == receipt['source'][component] == expected, 'source mismatch ' + component)
    for unit in UNITS:
        check(file_hash(work/'native/generated-core'/unit) == receipt['generated'][unit], 'C++ mismatch ' + unit)
    products = tuple(receipt['exported'])
    check(products in (PLAYABLE,MEDIA), 'unexpected delivery')
    check(record['media'] == receipt['media'], 'CLI and session outputs differ')
    check(verify_media(step,products) == {k:record['media'][k] for k in products}, 'delivered files changed')
    if version == 'A':
        check(record['media'] == profile['evidence']['media'], 'different baseline')
    return dict(profile=name, variant=version, qualification=False, comparedProducts=len(MEDIA),
                deliveredProducts=len(products), media=record['media'], fields=record['fields'],
                candidates=record['candidates'], intervalsMs=record['intervalsMs'],
                sessionMs=receipt['editToVerifiedMs'], objects={k:len(v) for k,v in record['objects'].items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('name')
    parser.add_argument('version',choices=('A','B'))
    parser.add_argument('step',type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.work,args.name,args.version,args.step)))
