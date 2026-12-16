#include "platform/ps1/Ps1ReferenceCapacity.hpp"

#include <cassert>
#include <cstdio>
#include <vector>

namespace {
struct Entity { unsigned id; };

/// Host substitute for EASTL's explicit capacity operation. Replaces the array without deleting pointees.
struct References : std::vector<Entity*> {
    unsigned changes = 0;
    void set_capacity(unsigned n) {
        assert(n > size() && n < capacity());
        std::vector<Entity*> changed;
        changed.reserve(n);
        changed.insert(changed.end(), begin(), end());
        swap(changed);
        ++changes;
    }
};
}

int main() {
    using Policy = helengine::ps1::Ps1ReferenceCapacity;
    Policy trim;
    References refs;
    Entity entities[200]{};
    unsigned tries = 0;
    bool allowed = true;
    const auto available = [&](unsigned bytes) {
        assert(bytes % sizeof(Entity*) == 0 && bytes >= Policy::Floor * sizeof(Entity*));
        ++tries;
        return allowed;
    };
    for (unsigned i = 0; i < 200; ++i) {
        entities[i].id = i;
        refs.push_back(&entities[i]);
    }
    refs.reserve(256);
    const auto high = refs.capacity();
    for (unsigned i = 0; i < Policy::LowFrames * 2; ++i) trim.Observe(refs, available);
    assert(!tries && refs.capacity() == high);
    for (unsigned i = 0; i < Policy::LowFrames; ++i) {
        refs.resize(16);
        for (unsigned j = 1; j < Policy::LowFrames; ++j) trim.Observe(refs, available);
        refs.resize(200);
        trim.Observe(refs, available);
    }
    assert(!tries && refs.capacity() == high);
    refs.resize(16);
    allowed = false;
    for (unsigned i = 0; i < Policy::LowFrames; ++i) trim.Observe(refs, available);
    assert(tries == 1 && !refs.changes && refs.capacity() == high);
    allowed = true;
    for (unsigned i = 0; i < Policy::LowFrames; ++i) trim.Observe(refs, available);
    assert(tries == 2 && refs.changes == 1 && refs.capacity() == 24);
    for (unsigned i = 0; i < 16; ++i) assert(refs[i] == entities + i && refs[i]->id == i);
    for (unsigned i = 16; i < 24; ++i) refs.push_back(entities + i);
    assert(refs.capacity() == 24);
    for (unsigned i = 24; i < 200; ++i) refs.push_back(entities + i);
    for (unsigned i = 0; i < 200; ++i) assert(refs[i] == entities + i);
    refs.clear();
    for (unsigned i = 0; i < Policy::LowFrames * 3; ++i) trim.Observe(refs, available);
    assert(tries == 3 && refs.changes == 2 && refs.capacity() == Policy::Floor);
    std::puts("PS1_REFERENCE_CAPACITY_PASS hysteresis=1 pressure=1 order=1 regrowth=1 empty=1");
}
