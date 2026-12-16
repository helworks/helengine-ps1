// Standalone protocol test for a patched Mednafen tree. No BIOS, driver or card file.
// Run test_card.sh against the configured sources. No state or log modules are linked.
#include "psx.h"
#include "frontio.h"
#include "input/memcard.h"
#include "input/multitap.h"
#include "emucap_profile.h"
#include <cassert>
#include <memory>
#include <cstdio>
#include <cstdlib>
#ifdef NDEBUG
#error "Assertions must be enabled"
#endif

namespace Mednafen {
bool MDFNSS_StateAction(StateMem*, unsigned, bool, const SFORMAT*, const char*, bool) noexcept { std::abort(); }
}
extern "C" int trio_snprintf(char*, size_t, const char*, ...) { std::abort(); }
namespace MDFN_IEN_PSX {
PSXProfile EmucapProfile;
#ifdef WANT_DEBUGGER
void PSX_DBG(uint32, const char*, ...) noexcept {}
#endif
}
using namespace MDFN_IEN_PSX;

static uint8 transfer(InputDevice& device, uint8 send, unsigned speed, unsigned next, bool ack = true)
{
    uint8 result = 0;
    for (unsigned bit = 0; bit < 8; ++bit) {
        assert(device.CardSpeed() == speed);
        int32 delay = 0;
        result |= unsigned(device.Clock((send >> bit) & 1, delay)) << bit;
        const int32 expected = bit == 7 && ack ? int32((256 + next - 1) / next) : 0;
        assert(delay == expected);
    }
    assert(device.CardSpeed() == next);
    return result;
}

static void begin(InputDevice& device, uint8 address, char command, unsigned speed)
{
    device.SetDTR(false);
    assert(device.CardSpeed() == 1);
    device.SetDTR(true);
    transfer(device, address, 1, 1);
    transfer(device, command, 1, speed);
    assert(transfer(device, 0, speed, speed) == 0x5a);
    assert(transfer(device, 0, speed, speed) == 0x5d);
    transfer(device, 0, speed, speed);
    transfer(device, 37, speed, speed);
}

static void roundtrip(InputDevice& device, uint8 address, unsigned read, unsigned write)
{
    EmucapProfile.card_read = read;
    EmucapProfile.card_write = write;
    begin(device, address, 'W', write);
    uint8 checksum = 37;
    for (unsigned i = 0; i < 128; ++i) {
        const uint8 data = uint8(i * 3 + read + 17 * write);
        checksum ^= data;
        transfer(device, data, write, write);
    }
    transfer(device, checksum, write, write);
    assert(transfer(device, 0, write, write) == '\\');
    assert(transfer(device, 0, write, write) == ']');
    assert(transfer(device, 0, write, 1, false) == 'G');

    begin(device, address, 'R', read);
    assert(transfer(device, 0, read, read) == '\\');
    assert(transfer(device, 0, read, read) == ']');
    assert(transfer(device, 0, read, read) == 0);
    assert(transfer(device, 0, read, read) == 37);
    for (unsigned i = 0; i < 128; ++i)
        assert(transfer(device, 0, read, read) == uint8(i * 3 + read + 17 * write));
    assert(transfer(device, 0, read, read) == checksum);
    assert(transfer(device, 0, read, 1, false) == 'G');
    begin(device, address, 'R', read);
    device.SetDTR(false);
    assert(device.CardSpeed() == 1);
}

int main()
{
    std::unique_ptr<InputDevice> cards[4];
    InputDevice pads[4];
    InputDevice_Multitap tap;
    for (unsigned i = 0; i < 4; ++i) {
        cards[i].reset(Device_Memcard_Create());
        tap.SetSubDevice(i, &pads[i], cards[i].get());
    }
    tap.SetDTR(false);
    for (unsigned read = 1; read <= 16; ++read)
        for (unsigned write = 1; write <= 16; ++write)
            roundtrip(*cards[0], 0x81, read, write);
    for (unsigned i = 0; i < 4; ++i)
        roundtrip(tap, 0x81 + i, 16 - i, 1 + i);
    // Invalid XOR must still fail without marking the card dirty.
    InputDevice& card = *cards[0];
    const uint64 dirty = card.GetNVDirtyCount();
    begin(card, 0x81, 'W', 4);
    for (unsigned i = 0; i < 128; ++i)
        transfer(card, 0, 4, 4);
    transfer(card, 0, 4, 4);
    transfer(card, 0, 4, 4);
    transfer(card, 0, 4, 4);
    assert(transfer(card, 0, 4, 1, false) == 'N');
    assert(card.GetNVDirtyCount() == dirty);
    card.SetDTR(false);
    // A controller selection and poll must never re-use the previous card command.
    cards[0]->SetDTR(true);
    transfer(*cards[0], 0x01, 1, 1, false);
    transfer(*cards[0], 0x42, 1, 1, false);
    assert(EmucapProfile.Configure("8000:256:16:16:16:16"));
    roundtrip(*cards[0], 0x81, 16, 16);
    roundtrip(tap, 0x84, 16, 16);
    assert(EmucapProfile.Configure("100:2"));
    roundtrip(*cards[0], 0x81, 1, 1);
    puts("256 direct R/W combinations, four multitap slots and maximum profile passed");
}
