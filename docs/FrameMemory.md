# PS1 renderer memory

The renderer allocates stable pages for work it actually submits. A scene with a single camera keeps one inline ordering table per display parity. Additional cameras allocate one table each. Flat triangles, lit triangles, UI shapes and shared textured commands grow in pages of 32. The CPU staging queue grows in groups of 32 items and retained text grows by one label at a time.

## Configure from native game code

Include `platform/ps1/rendering/Ps1FramePages.hpp`. Assign the resolver once in resident code during initialization. Keep the function and all state it reads resident across scene module unloads. The scene ID is borrowed only during the call. No dynamic allocation is required in the resolver.

```cpp
#include "platform/ps1/rendering/Ps1FramePages.hpp"
#include <cstring>

namespace {
bool wideView = false;

void ConfigureScene(const char* scene, helengine::ps1::Ps1FrameProfile& p) {
    if (std::strcmp(scene, "outdoor") != 0) return;
    p.Cameras = 1;
    p.LimitBytes = (wideView ? 96u : 48u) * 1024u;
    p.UiStagingBytes = 24u * 1024u;
    p.CachedLabels = 2;
    p.IdleSubmissions = 8;
}
}

void InstallFrameProfile() {
    helengine::ps1::ResolvePs1FrameProfile = ConfigureScene;
}
```

The host resolves the last loaded scene after the Core frame boundary and before drawing. Additive passes share this profile. Each invocation starts with the defaults. A game can change its own state during update and the next resolution will apply it. Use a stable profile for normal play. A changed profile fences and releases the old GPU pages, so continuous changes cause allocation churn. A new transition retires the previous scene's buffers before the next update when it is already pending at frame entry.

| Setting | Default | Scope |
|---|---:|---|
| LimitBytes | 229376 | One parity, including extra camera tables and transient overflow |
| UiStagingBytes | 81920 | Shared CPU pages for commands and cached label entries |
| CachedLabels | 8 | Set to zero for uncached layout |
| IdleSubmissions | 8 | Unused tail pages shrink on the ninth consecutive underused submission of that parity or CPU frame. Zero releases on the first eligible reclaim |
| Cameras | 8 | One to eight passes |
| Flat, Gouraud | 65535 each | Counters also constrained by available bytes, legacy diagnostic limits and the shared overflow cap |
| Ui, Textured | 256, 512 | Maximum UI shape triangles and shared textured slots. Textured 3D triangles retain the 448-slot ceiling |

Budgets are ceilings. The renderer charges the retail allocator header and alignment on each page. It cannot guarantee that a large enough free block exists. The first camera table, inline clear commands, staging pointer array, strings and other Core allocations are outside those page budgets. Extra flat and Gouraud chunks above the base pools still use the existing shared 160 KiB transient limit. They are reclaimed after the DMA fence and may be allocated again on the next frame.

CPU staging hands copied packet data to the GPU chain. Text cache misses can use normal layout. A required page allocation failure rejects the command through the existing failure path. A profile with too little capacity can fail a frame. Verify the largest composition, including overlays, before reducing limits.

## Performance panel

A scene with a resolved FPS font draws its panel once after the final camera. The PS1 2D renderer uses two opaque rectangles and 34 native 5 by 7 sprites. The fixed positions preserve the decimal columns and the separator across samples. The SDK applies the current drawing offset.

The first visible frame allocates 1,168 bytes of command storage plus allocator overhead and uploads a 576-byte 4-bit glyph atlas with its palette. The CPU upload buffer lives on the stack only during initialization. Each display parity has one 144-word command packet. Subsequent frames reuse these packets, updating each only when its sample changes. The commands are separate from the scene's UI staging pages. Include them in the heap budget and count the atlas in VRAM.

When the panel disappears the renderer waits for the previous chain to finish, releases the atlas and frees both packets. If storage is unavailable it logs `PS1_PANEL_UNAVAILABLE` once, continues rendering the game, and retries the next time the panel becomes visible.

## Read the counters

The native frame report includes `PS1_BUFFERS` and `PS1_STAGING`. The former gives the current parity's dynamic payload, combined reservations, peak combined reservation, per-parity limit and inline context size. The latter gives allocated CPU pages, peak, capacity in staged commands, label slots and staging limit. GPU page peaks restart on a profile change or forced retirement. These bytes already appear in the application heap.

The HUD RAM figure uses the allocator's historical high-water address plus the sampled stack. A smaller active heap can coexist with a high HUD value. Compare free bytes and the largest contiguous free block when sizing streaming requests. A drawable-list slot is a reference, not storage for an entire object, material or mesh.

## Validation

The frame page fixture in the scene module test suite exercises allocation failure, byte and packet limits, duplicate insertion, page address stability, reclamation delay, destructors and DMA fence ordering. The authored-scene measurement build uses a separate test host. Its synthetic grid uses the cooked cube and solid material, one shared camera, a light, fixed transforms and no per-object animation. It samples 15 frames after six warm-up frames at each load and removes the extra entities on the way down. The 32 by 32 mutable texture is uploaded before a sprite uses it. The full Cube Test scene is a separate 90-frame measurement with its own UI and animation.

The 2 MiB, 100% CPU Linux emulator run measured 1,568 bytes of combined GPU pages for one lit cube, 37,800 for 200 and 1,568 on return. The scene profile changed from 4 to 64 KiB per parity at 16 cubes and back to 4 KiB before the texture step. ObjectManager list capacities remained at 256 after removal. These measurements use shared geometry and do not predict the cost of 200 unique assets.
