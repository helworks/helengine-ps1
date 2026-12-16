# HVID playback on PlayStation

For this checkout the format specification is in `C:\dev\helworks\helengine\docs\specs\hvid-v1.md`. The asset and disc conventions are in `C:\dev\helworks\helengine-ps1\docs\HvidAssets.md`. The authored example is in `C:\dev\helprojs\demodisc\assets\codebase\video\VideoPlaybackComponent.cs`.

## Playing from a scene

Package one or more verified videos as external ISO files. A scene-module build with HVID inputs registers a single backend with Core. Access it through Core.VideoPlayer. Check availability before opening. Call Open with the ISO alias, such as INTRO.HVD, then SetLoop, SetVolume and Play. Observe State and Error while streaming. Seek and CurrentTime use seconds. Call Stop before changing scenes. Core continues pumping the backend to finish the asynchronous CD pause. An explicit Stop does not dispatch OnFinished.

The CD transport is exclusive while reading. The video occupies the 320 by 240 area starting at VRAM x=320 and y=0. The renderer copies the last decoded image into the active framebuffer after clearing and before drawing UI. SPU voice 23 and the upper streaming area beginning at 0x70000 are reserved during playback. The audio IRQ advances the sample clock. A missed video deadline can skip independent pictures while retaining their audio. Looping restarts the stream and can introduce a short break during prefill.

## Memory profiles

The default scene-module build targets 2 MiB. Set `$env:HELENGINE_PS1_DEVELOPMENT_8MIB = '1'` before the build or supply `-Development8MiB` to `C:\dev\helworks\helengine-ps1\scripts\build.ps1` for an 8 MiB development disc. Clear the setting or set it to 0 for retail. Do not use the development disc on a 2 MiB system. Select matching RAM in the private Linux launcher. CPU percentage is an independent emulator setting.

The development image keeps code modules and boot payloads in low RAM. It moves the 64 KiB stack reserve to 0x807f0000, with the initial stack pointer at 0x807fff00, and enlarges the heap. The linker, PS-X EXE, SYSTEM.CNF, cache key and scene-module validation use the selected profile. The default memory checker rejects the development image. Use --dev-8mb to require that image explicitly.

In both profiles the native player reserves its 128 KiB sector ring and five packet slots only when opening a movie. It bounds the run-level allocation by the tighter of picture geometry and maximum compressed packet bits. Closing releases the decoder and packet storage. The ring survives until the CD completion callback, so a pending DMA cannot target freed memory.

## Demo Disc measurements

Both images boot the main menu and include the Video Playback scene. They contain ten external HVID files. The test verified their full contents at sector-aligned offsets, checked the CUE and BIN hashes, and compared the BIOS stack with the ELF and EXE. In Rendering, choose Video Playback. Use Triangle to hide the overlay, Cross to accept, and Circle to return. The Windows Play equivalent for Triangle is B.

| Evidence | Location |
| --- | --- |
| Retail disc | `C:\dev\helworks\builds\helengine-ps1\ps1\hvid-retail\helengine_ps1.cue` |
| Development disc | `C:\dev\helworks\builds\helengine-ps1\ps1\hvid-development\helengine_ps1.cue` |
| Fullscreen at 8 MiB and 400% | `C:\dev\helworks\builds\helengine-ps1\ps1\demo-disc-8mb.mp4` |
| Fullscreen at 2 MiB and 100% | `C:\dev\helworks\builds\helengine-ps1\ps1\demo-disc-2mb.mp4` |
| Development overlay | `C:\dev\helworks\builds\helengine-ps1\ps1\demo-disc-telemetry.mp4` |
| Retail overlay | `C:\dev\helworks\builds\helengine-ps1\ps1\demo-disc-2mb-telemetry.mp4` |
| Return to menu | `C:\dev\helworks\builds\helengine-ps1\ps1\demo-disc-return.png` |
| Reentry and second playback | `C:\dev\helworks\builds\helengine-ps1\ps1\demo-disc-reentry.log` |
| Windows FFmpeg reference | `C:\dev\helworks\builds\helengine-ps1\windows\hvid-52.mp4` |

The authored renderer schedules decoding ahead of the audio cursor to cover measured decoder work and two NTSC fields for queued presentation. Frame discard still uses the current SPU time. At 8 MiB and 400% the final fullscreen capture matched all nine central flashes with audio. The median image delay was 56.7 ms and the maximum was 90 ms. At 2 MiB and 100% the overlay reported 11 video FPS and 36 discarded pictures around frame 151. With the overlay hidden the normal-quality recording contained all nine audio pulses and seven flashes. A 60 FPS recording with the overlay enabled showed six flashes. Both retail captures failed the strict nine-pair check. Do not extrapolate the standalone numbers to the engine scene.

The development reentry run returned to the menu after playback and started frame zero again. The retail control run changed resolution, rate and quality before returning to the menu. Those lifecycle tests and the development overlay recording preceded the last HUD toggle build. Only the standalone probe counts allocator calls. The scene high-water readings alone cannot rule out leaks.

The repeat with the HUD hidden at 60 capture FPS detected nine pairs for each quality. Normal quality measured 86.7 ms median and 120 ms peak. Low quality measured 76.7 ms median and 110 ms peak. Both exceeded the 100 ms capture test limit. The log of the first attempt to change quality showed only TEST.HVD. Its evidence is labeled normal. The later run explicitly opened TEST.LOW.

* `C:\dev\helworks\builds\helengine-ps1\ps1\demo-disc-2mb-normal-60.mp4`
* `C:\dev\helworks\builds\helengine-ps1\ps1\demo-disc-2mb-low-60.mp4`

The host checker `C:\dev\helworks\helengine-ps1\tests\host\check_hvid_disc.py` accepts a build directory, an input video directory and --ram-mb 2 or 8. It checks the ELF, EXE, SYSTEM.CNF and byte ranges of every video against the sources and receipts. To check a capture, run `C:\dev\helworks\helengine-ps1\tests\host\check_hvid_capture.py` with its MP4 and --capture-fps 30 or 60. The recording rate is independent of the HVID frame rate.

## Reproducing the standalone measurements

Use a fresh working directory from Sweet Storage, supplied as $WorkRoot, with the locked Docker toolchain installed. Run PowerShell from `C:\dev\helworks\helengine-ps1`. The probe uses the same player as the authored backend and includes allocation accounting.

```powershell
$image = (Get-Content toolchain.lock.json -Raw | ConvertFrom-Json).image.reference
docker run --rm --network none --mount "type=bind,source=$pwd,target=/work,readonly" --mount "type=bind,source=$WorkRoot,target=/product" -w /work $image make -j6 NATIVE_OBJECT_ROOT=/product/hvid-objects BINDIR=/product/ HVID_PROBE=1 all
if ($LASTEXITCODE) { throw 'Native compilation failed' }
Copy-Item 'C:\dev\helprojs\demodisc\assets\videos\ps1\TEST.hvid' "$WorkRoot\TEST.HVD"
python -B scripts\pack-hvid-probe.py $WorkRoot
```

Transfer the resulting BIN, CUE, launch receipt and Linux launcher only to an authorized private game-test directory on helena@192.168.15.12. The launcher checks the two hashes and starts its own Xvfb and portable emulator. Use `python3 launch_in_emulator_linux.py --hvid --ram-mb 8 --cpu-percent 400 --measure` there. For retail settings use 2 and 100. Omit --measure to capture the game window and private audio. Keep normal 2x CD speed for all runs. A run must reach HVID_DONE with no HVID_ERROR. The probe plays the entire stream, loops, pauses, resumes, seeks, stops, opens again and reaches the end of the last second. The instrumented version reports HVID_ALLOC and HVID_RELEASE.

## Results from isolated DuckStation runs

The five sources are the normal-quality Demo Disc assets. Each entry is presented pictures divided by total pictures in the first traversal. The 52-second file is 9,587,520 bytes. Other sources run for ten seconds. There were zero measured SPU underruns in all ten final runs.

| Picture and target | 8 MiB at 400% | 2 MiB at 100% | Retail mean VLC ms | Retail mean MDEC and DMA ms | Retail peak absolute drift ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| 256x192 15 FPS | 780/780 | 780/780 | 16.33 | 21.17 | 90 |
| 320x240 15 FPS | 150/150 | 148/150 | 20.44 | 31.32 | 117 |
| 320x240 24 FPS | 240/240 | 149/240 | 16.01 | 31.32 | 92 |
| 320x240 30 FPS | 300/300 | 149/300 | 13.73 | 31.31 | 82 |
| 320x240 letterbox 15 FPS | 150/150 | 148/150 | 17.89 | 31.30 | 115 |

Use 256x192 at 15 FPS as the conservative starting point on retail settings. The DMA interval includes waiting for MDEC output and GPU transfer. Peak absolute drift is sampled in the player. It differs from measuring the alignment of a recorded flash and tone, which also includes capture startup and video sampling. These measurements cover emulation of the standalone runtime. They exclude scene and UI overhead and do not establish physical console performance.

All ten standalone runs reported zero allocations during continuous playback and a return to the pre-open count after release. The counters cover wrapped libc allocation functions and exclude unrelated scene code. The probe links against the 2 MiB map in both emulator configurations. The authored development build also exercises the expanded linker map.

Evidence for this checkout is in `C:\dev\helworks\builds\helengine-ps1\ps1\compact\hvid-benchmarks.csv`, `C:\dev\helworks\builds\helengine-ps1\ps1\probe-hvid.mp4` and `C:\dev\helworks\builds\helengine-ps1\ps1\probe-sync.json`. The capture is a separate ten-second test pattern played through a loop. The benchmark checker compares video hashes and player counters. The capture checker measures central flash and tone pairs.
