#pragma once

#include <cstdint>

namespace helengine::ps1 {

// One instance per directly connected controller. Its lifetime must cover
// AdvancedPad polling. The default leaves the controller mode untouched.
// PreferAnalog tries once on connection and leaves the Analog button usable.
class Ps1DualShock final {
  public:
    enum class Mode { Preserve, PreferAnalog };

    template <class AdvancedPad>
    void Attach(AdvancedPad& pad, unsigned port = 0, Mode mode = Mode::Preserve) {
        preferAnalog = mode == Mode::PreferAnalog;
        triedMode = false;
        state = Probe;
        Stop();
        pad.setPollRequest(port, this, [](void* context, std::uint8_t reply) {
            return static_cast<Ps1DualShock*>(context)->NextRequest(reply);
        });
    }

    bool Ready() const { return state == Running; }

    // Right is a binary motor. Left accepts the entire eight-bit range.
    void SetVibration(std::uint8_t small, std::uint8_t large) {
        read[3] = Ready() && small >= 128;
        read[4] = Ready() ? large : 0;
    }
    void Stop() { read[3] = read[4] = 0; }

  private:
    enum State : std::uint8_t { Probe, RequestMode, SetMode, Enter, Map, Exit, Running, Unsupported };
    State state = Probe;
    bool preferAnalog = false, triedMode = false;
    std::uint8_t read[9] = {1, 0x42};

    // https://psx-spx.consoledev.net/controllersandmemorycards/#controllers-vibrationrumble-control
    const std::uint8_t* NextRequest(std::uint8_t reply) {
        static constexpr std::uint8_t enter[9] = {1, 0x43, 0, 1};
        static constexpr std::uint8_t enable[9] = {1, 0x44, 0, 1, 0};
        static constexpr std::uint8_t map[9] = {1, 0x4d, 0, 0, 1, 0xff, 0xff, 0xff, 0xff};
        static constexpr std::uint8_t leave[9] = {1, 0x43};
        constexpr std::uint8_t analog = 0x73, config = 0xf3;

        if (state == RequestMode && (reply == 0x41 || reply == analog)) {
            state = SetMode;
            return enable;
        }
        if (state == SetMode && reply == config) {
            state = Map;
            return map;
        }
        if (state == Probe && preferAnalog && !triedMode && reply == 0x41) {
            triedMode = true;
            state = RequestMode;
            return enter;
        }
        // A digital-only pad can ignore 43h. Do not keep interrupting its reads.
        if (state == RequestMode || state == SetMode) {
            state = Probe;
            return reply == config ? leave : nullptr;
        }
        if (reply == 0xff) triedMode = false;
        if (reply == analog) triedMode = true;

        // Only a config-mode response to 4Dh confirms actuator mapping.
        // Also recover a controller left in config mode by another program.
        if (state == Exit && reply == config) {
            state = Running;
            return read;
        }
        if (reply == config) {
            Stop();
            state = state == Map ? Exit : Probe;
            return leave;
        }
        if (state == Enter && reply == analog) {
            state = Map;
            return map;
        }
        if (state == Enter || state == Map || state == Exit) {
            // Some analog pads reject configuration. Preserve ordinary input
            // and avoid probing again until a normal poll sees a disconnect.
            Stop();
            state = Unsupported;
            return nullptr;
        }
        if (reply != analog) {
            Stop();
            state = Probe;
            return nullptr;
        }
        if (state == Unsupported) return nullptr;
        if (state == Probe) {
            state = Enter;
            return enter;
        }
        state = Running;
        return read;
    }
};

}  // namespace helengine::ps1
