// g++ -std=c++20 -Itests/host/ui-batch-spy -Isrc -Ithird_party/nugget tests/host/Ps1UiBatchTests.cpp
#include "platform/ps1/rendering/Ps1UiBatch.hpp"
#include <cassert>

using namespace helengine::ps1;

constexpr Ps1UiAtlas16 atlas{768, 256};
constexpr Ps1UiGridFont font(atlas, "AB1", 2, 0, 20, 9, 11, 6, 8);

int main() {
    psyqo::GPU gpu;
    alignas(4) std::uint8_t pixels[16]{};
    assert(!atlas.Upload(gpu, pixels, 14, 4, 2));
    assert(!atlas.Upload(gpu, pixels + 1, 8, 2, 2));
    assert(!atlas.Upload(gpu, pixels, 516, 258, 1));
    assert(atlas.Upload(gpu, pixels, sizeof(pixels), 4, 2));
    assert(gpu.Uploads == 1 && gpu.Last.pos.x == 768 && gpu.Last.pos.y == 256);

    Ps1UiBatch<3> batch;
    Ps1FrameContext frame;
    auto render = [&](int x, unsigned layer, Ps1UiBlend blend) {
        frame.Commands.clear();
        batch.Begin(frame);
        batch.Text(font, 40, 16, "A 1", 8, 0x123456, 5, Ps1TextAlignment::Center);
        batch.FillRect(10, 9, 1, 2, 0x99ccff, 5);
        batch.Sprite(atlas, x, 2, 8, 4, 0, 1, 8, 4, 0x808080, layer, blend);
        return batch.End();
    };
    assert(render(6, 2, Ps1UiBlend::Half));
    auto& v = frame.Commands;
    assert(v.size() == 5 && batch.SpriteCount() == 3);
    assert(v[0].a.x == 28 && v[0].a.v == 20 && v[0].color == 0x563412);
    assert(v[1].a.x == 44 && v[1].a.v == 31 && v[1].b.x == 50);
    assert(!v[2].sprite && !v[3].sprite && v[3].b.x == 11 && v[3].b.y == 11 && v[3].c.x == 10);
    assert(v[4].sprite && v[4].semi && !v[4].add);
    const auto rev = v[4].revision;
    assert(rev && render(6, 7, Ps1UiBlend::Half));
    assert(v[4].layer == 7 && v[4].revision == rev);
    assert(render(6, 7, Ps1UiBlend::Add));
    assert(v[4].semi && v[4].add && v[4].revision != rev);
    const auto addRevision = v[4].revision;
    assert(render(7, 7, Ps1UiBlend::Add) && v[4].revision != addRevision);
    assert(render(7, 7, Ps1UiBlend::Opaque) && !v[4].semi && !v[4].add);

    frame.Limit = 1;
    assert(!render(6, 7, Ps1UiBlend::Opaque));
    frame.Limit = 512;
    batch.Begin(frame);
    batch.Text(font, 40, 10, "AB1A", 6, 0xffffff, 1);
    assert(!batch.End());
    frame.Building = false;
    assert(!render(6, 7, Ps1UiBlend::Half));
    frame.Building = true;
    assert(render(6, 7, Ps1UiBlend::Half));
    assert(!batch.End());
    assert(Ps1UiBatch<3>::ImmediateQuad(frame, atlas, {}, {}, {}, {}, 0xffffff, 1, Ps1UiBlend::Opaque));
    assert(frame.Commands.back().revision == 0);
}
