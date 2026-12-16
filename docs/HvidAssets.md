# External PS1 HVID videos

Place pre-encoded HVID v1 files directly in the project's `assets/videos/ps1/` directory. The build does not encode video. The authored wrapper forwards this directory to the native build through `HELENGINE_PS1_HVID_ROOT`.

For a direct editor build, set `HELENGINE_PS1_HVID_ROOT` to the absolute project directory containing these files before starting the editor. For a direct native wrapper invocation, pass `-HvidRoot <absolute-directory>` to `scripts/build.ps1`. An absent directory needs no setting; an explicitly selected directory must exist. An existing empty directory keeps HVID disabled. The existing scene-module CD build is required whenever there are videos.

Disc naming is deterministic and case insensitive:

| Project file | Disc root file |
| --- | --- |
| `TEST.hvid` | `TEST.HVD` |
| `TEST.low.hvid` | `TEST.LOW` |
| `INTRO.hvid` | `INTRO.HVD` |
| `INTRO.low.hvid` | `INTRO.LOW` |

Bases must have 1 through 8 ASCII letters, digits or underscores. An optional variant must have 1 through 3 of the same characters. Names are uppercased without truncation; collisions, reserved disc names, invalid containers and linked inputs fail the build. Files in nested directories are outside this input convention.

The native wrapper copies the video inputs and the existing engine verifier (`C:\dev\helworks\helengine\tools\helvideo\{helvideo,hvid_format,spu,bs_v2,working_files}.py`) into the fixed build directory. The CD builder invokes `helvideo.py verify` before staging the ISO names, then passes each staged video to the existing `pack-scene-module-disc.py --module` interface. Original videos remain unchanged. Source names, disc names, lengths and SHA-256 values appear under `externalHvid` in the scene-module receipt.

HVID files never enter authored asset declarations or `ASSETS.BIN`. The embedded archive packer also rejects `.hvid` declarations and HVID magic under another extension. GNU make receives `HVID=1` only when video inputs exist (`HVID=0` otherwise). The Makefile owns the conditional native driver/source selection.

Video bytes and verifier bytes participate in the existing CD result cache key. Replacing a video while retaining its length or timestamp, changing its name, removing it, or changing the verifier prevents reuse of an earlier CD. Unchanged inputs can reuse only a complete verified artifact set.

Run the focused tests from the PS1 checkout (paths below match the standard workspace):

```powershell
# Set $WorkRoot to the absolute path of the Sweet Storage lease for this test.
python -B C:\dev\helworks\helengine-ps1\scripts\test-hvid-assets.py --fixture C:\dev\helworks\builds\helengine-ps1\windows\test.hvid --validator C:\dev\helworks\helengine\tools\helvideo\helvideo.py --output-root "$WorkRoot" -v
& C:\dev\helworks\helengine-ps1\scripts\test-hvid-wrapper-cache.ps1 -WorkRoot "$WorkRoot" -Fixture "C:\dev\helworks\builds\helengine-ps1\windows\test.hvid"
```

These tests reuse an existing video, package it through `--module`, verify byte identity in the disc, reject accidental resident embedding, and exercise wrapper cache invalidation without a compiler or emulator.
