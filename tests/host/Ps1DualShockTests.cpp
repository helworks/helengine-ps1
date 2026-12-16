#include "platform/ps1/Ps1DualShock.hpp"

#include <cassert>
#include <initializer_list>
#include <cstring>

using helengine::ps1::Ps1DualShock;
using Byte = std::uint8_t;

struct Pad {
    void* context;
    const Byte* (*request)(void*, Byte);
    void setPollRequest(unsigned port, void* user, decltype(request) callback) {
        assert(port == 0);
        context = user;
        request = callback;
    }
    const Byte* poll(Byte reply) { return request(context, reply); }
    void expect(Byte reply, const Byte (&command)[9]) {
        const auto* next = poll(reply);
        assert(next && !std::memcmp(next, command, 9));
    }
};

int main() {
    Pad pad{};
    Ps1DualShock motor;
    motor.Attach(pad);
    constexpr Byte enter[9] = {1, 0x43, 0, 1};
    constexpr Byte map[9] = {1, 0x4d, 0, 0, 1, 255, 255, 255, 255};
    constexpr Byte leave[9] = {1, 0x43};
    constexpr Byte stop[9] = {1, 0x42};
    for (Byte reply : {0xff, 0x41, 0x53, 0x80, 0x12}) {
        assert(!pad.poll(reply) && !motor.Ready());
    }
    auto connect = [&]() {
        pad.expect(0x73, enter);
        pad.expect(0x73, map);
        pad.expect(0xf3, leave);
        assert(!motor.Ready());
        motor.SetVibration(255, 255);
        pad.expect(0xf3, stop);
        assert(motor.Ready());
    };
    connect();
    motor.SetVibration(245, 163);
    pad.expect(0x73, {1, 0x42, 0, 1, 163});
    motor.SetVibration(127, 255);
    pad.expect(0x73, {1, 0x42, 0, 0, 255});
    motor.SetVibration(128, 0);
    pad.expect(0x73, {1, 0x42, 0, 1, 0});
    motor.Stop();
    pad.expect(0x73, stop);
    motor.SetVibration(255, 255);
    assert(!pad.poll(0xff) && !motor.Ready());
    connect();
    assert(!pad.poll(0x41));
    pad.expect(0x73, enter);
    assert(!pad.poll(0xff)); // Refusal on entry
    assert(!pad.poll(0x73));
    assert(!pad.poll(0xff));
    pad.expect(0x73, enter);
    pad.expect(0x73, map);
    assert(!pad.poll(0x73)); // No config reply
    assert(!pad.poll(0x73));
    assert(!pad.poll(0xff));
    pad.expect(0xf3, leave); // Starting in config mode
    connect();

    motor.Attach(pad, 0, Ps1DualShock::Mode::PreferAnalog);
    assert(!pad.poll(0xff));
    pad.expect(0x41, enter);
    pad.expect(0x41, {1, 0x44, 0, 1, 0});
    pad.expect(0xf3, map);
    pad.expect(0xf3, leave);
    pad.expect(0xf3, stop);
    pad.expect(0x73, stop);
    assert(motor.Ready());
    // Respect manual toggles until a physical reconnect.
    assert(!pad.poll(0x41) && !motor.Ready());
    assert(!pad.poll(0x41));
    assert(!pad.poll(0xff));
    pad.expect(0x41, enter);
    assert(!pad.poll(0xff));
    for (int i=0; i<60; ++i) assert(!pad.poll(0x41));
    assert(!pad.poll(0xff));
    connect();
}
