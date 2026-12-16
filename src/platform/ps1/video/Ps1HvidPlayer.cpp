#include "platform/ps1/video/Ps1HvidPlayer.hpp"

#include "common/syscalls/syscalls.h"
#include "psyqo/gpu.hh"
#include "psyqo/alloc.h"

namespace helengine::ps1 {

Ps1HvidPlayer::Ps1HvidPlayer(psyqo::GPU& gpu, psyqo::CDRomDevice& device, Ps1SdkDiscSectorReader& reader)
    : Gpu(gpu), Reader(reader), Disc(device), Video(gpu) {
    for (unsigned i = 0; i < 256; ++i) {
        unsigned value = i;
        for (unsigned bit = 0; bit < 8; ++bit) value = (value >> 1) ^ ((value & 1) ? 0xedb88320u : 0);
        Table[0][i] = value;
    }
    for (unsigned slice = 1; slice < 4; ++slice) {
        for (unsigned i = 0; i < 256; ++i) {
            const unsigned previous = Table[slice - 1][i];
            Table[slice][i] = Table[0][previous & 255] ^ (previous >> 8);
        }
    }
}

unsigned Ps1HvidPlayer::Crc(unsigned seed, const void* data, unsigned size) const {
    auto bytes = static_cast<const unsigned char*>(data);
    unsigned crc = ~seed;
    // All headers and payloads start on word boundaries in the HVID staging buffers.
    while (size >= 4) {
        const unsigned word = crc ^ *reinterpret_cast<const unsigned*>(bytes);
        crc = Table[3][word & 255] ^ Table[2][(word >> 8) & 255] ^
              Table[1][(word >> 16) & 255] ^ Table[0][word >> 24];
        bytes += 4;
        size -= 4;
    }
    while (size--) crc = Table[0][(crc ^ *bytes++) & 255] ^ (crc >> 8);
    return ~crc;
}

unsigned Ps1HvidPlayer::Pts(unsigned frame) const {
    return static_cast<unsigned>(static_cast<unsigned long long>(frame) * Rate * Den / Num);
}

bool Ps1HvidPlayer::Open(const char* path) {
    Close();
    if (!path || !*path) { Fail("HVID_ISO_NAME_INVALID"); return false; }
    unsigned n = 0;
    while (path[n] && path[n] != ';') {
        if (n >= 12 || path[n] == '/' || path[n] == '\\') { Fail("HVID_ISO_NAME_INVALID"); return false; }
        Name[n] = path[n];
        ++n;
    }
    Name[n++] = ';';
    Name[n++] = '1';
    Name[n] = 0;
    State = Status::Ready;
    Stage = Phase::Locate;
    Error = nullptr;
    Frames = Dropped = Underruns = Loops = Displayed = Current = Duration = Target = 0;
    Width = Height = VideoFps = DecodeUs = DmaUs = Buffered = AudioBuffered = BytesPerSecond = 0;
    DriftMs = 0;
    return true;
}

void Ps1HvidPlayer::Play() {
    if (State == Status::Paused) return Resume();
    if (State == Status::Finished || State == Status::Stopped) {
        Target = Current = 0;
        Stage = Phase::Locate;
    } else if (State != Status::Ready) return;
    State = Status::Playing;
}

void Ps1HvidPlayer::Pause() {
    if (State != Status::Playing) return;
    if (Running) Audio.Pause();
    State = Status::Paused;
}

void Ps1HvidPlayer::Resume() {
    if (State != Status::Paused) return;
    if (Running) Audio.Resume();
    State = Status::Playing;
}

void Ps1HvidPlayer::SetVolume(unsigned gain) {
    Gain = gain > 0x3fff ? 0x3fff : gain;
    if (AudioOpen) Audio.SetVolume(Gain);
}

void Ps1HvidPlayer::ResetQueue() {
    if (AudioOpen) Audio.Close();
    Running = Partial = AudioOpen = false;
    Count = Head = LastUnderrun = 0;
    Window = Gpu.now();
    WindowBytes = WindowFrames = 0;
}

void Ps1HvidPlayer::Close() {
    if (Finding) Reader.Cancel(this);
    Finding = false;
    ResetQueue();
    Disc.Close();
    Video.Close();
    psyqo_free(Queue);
    Queue = nullptr;
    Stage = Phase::Inactive;
    Image = false;
    State = Status::Closed;
}

void Ps1HvidPlayer::Stop() {
    if (State == Status::Closed) return;
    Close();
    State = Status::Stopped;
    Current = 0;
}

void Ps1HvidPlayer::Fail(const char* message) {
    ramsyscall_printf("HVID_ERROR %s offset=%u frame=%u\n", message, Offset, Next);
    Close();
    Error = message;
    State = Status::Faulted;
}

bool Ps1HvidPlayer::Header() {
    const auto* h = Scratch;
    if (h[0] != 0x44495648 || h[1] != 0x00600001 || h[2] != Sector ||
        h[8] != 0x32565342 || h[9] != 0x41555053 || h[10] != Rate || h[11] != 0x00040001 ||
        h[17] || h[18] != File.ByteLength || h[19] || h[21] || h[22] || h[23] != Crc(0, h, 92)) return false;
    Width = h[3] & 65535;
    Height = h[3] >> 16;
    Num = h[6];
    Den = h[7];
    Total = h[12];
    Duration = h[13];
    Limit = h[14];
    Index = h[16];
    IndexCrc = h[20];
    if (!Width || !Height || Width > 320 || Height > 240 || ((Width | Height) & 15) ||
        !h[4] || !h[5] || !Num || !Den || Den > 100000 || Num > 30 * Den || Num < 10 * Den ||
        !Total || Total > 1000000 || !Duration || Limit < Sector || Limit > MaxPacket || Limit % Sector ||
        (Limit / Sector) * Num > 150 * Den ||
        h[15] != (Total + 14) / 15 || Index < 2 * Sector || Index % Sector || Index > File.ByteLength ||
        File.ByteLength - Index != h[15] * 16 || Total >= Index / Sector) return false;
    return (static_cast<unsigned long long>(Total) * Rate * Den + Num - 1) / Num == Duration;
}

void Ps1HvidPlayer::StartStream(unsigned offset, unsigned frame) {
    Offset = offset;
    Next = frame;
    Stage = Phase::Stream;
    ramsyscall_printf("HVID_STREAM frame=%u\n", frame);
    if (!Audio.Open()) return Fail("SPU_OPEN");
    ramsyscall_printf("HVID_SPU_READY\n");
    AudioOpen = true;
    Audio.SetVolume(Gain);
}

void Ps1HvidPlayer::Seek(unsigned sample) {
    if (Stage != Phase::Stream && Stage != Phase::Index) return;
    ResetQueue();
    if (sample >= Duration) sample = Duration - 1;
    Target = static_cast<unsigned>(((static_cast<unsigned long long>(sample) + 1) * Num - 1) /
                                   (static_cast<unsigned long long>(Rate) * Den));
    Current = Pts(Target);
    Image = false;
    if (!Target) {
        if (!Disc.Seek(Sector)) return Fail("REWIND");
        StartStream(Sector, 0);
        return;
    }
    IndexPos = IndexHash = SeekOffset = 0;
    Stage = Phase::Index;
    if (!Disc.Seek(Index)) Fail("SEEK_INDEX");
}

// Check the sparse index a sector at a time, retaining just the selected entry.
void Ps1HvidPlayer::ReadIndex() {
    const unsigned remaining = File.ByteLength - Index - IndexPos;
    const unsigned size = remaining < Sector ? remaining : Sector;
    if (!Disc.Read(Scratch, size)) return;
    IndexHash = Crc(IndexHash, Scratch, size);
    for (unsigned i = 0; i < size / 4; i += 4) {
        const unsigned frame = (IndexPos / 16 + i / 4) * 15;
        const auto* row = Scratch + i;
        if (row[0] != frame || row[1] != Pts(frame) || row[3] || row[2] % Sector ||
            row[2] < Sector || row[2] >= Index) return Fail("INDEX_ENTRY");
        if (frame == Target / 15 * 15) SeekOffset = row[2];
    }
    IndexPos += size;
    if (size != remaining) return;
    if (IndexHash != IndexCrc || !SeekOffset || !Disc.Seek(SeekOffset)) return Fail("INDEX_CRC");
    StartStream(SeekOffset, Target / 15 * 15);
}

bool Ps1HvidPlayer::ReadPacket() {
    if (Next == Total || Count == Capacity) return false;
    auto& p = Queue[(Head + Count) % Capacity];
    if (!Partial) {
        if (Offset >= Index) { Fail("EARLY_END"); return false; }
        if (!Disc.Read(&p, Sector)) return false;
        Partial = true;
        const unsigned pts = Pts(Next);
        const unsigned end = Next + 1 == Total ? (Duration + 27) / 28 : Pts(Next + 1) / 28;
        if (p.Magic != 0x314d5246 || p.Number != Next || p.Pts != pts || p.AudioStart != pts / 28 * 28 ||
            p.AudioBytes != (end - pts / 28) * 16 || !p.AudioBytes || p.VideoBytes < 8 ||
            p.VideoBytes > Limit || p.Length > Limit || p.Length > Index - Offset ||
            p.Length != (32 + p.AudioBytes + p.VideoBytes + Sector - 1) / Sector * Sector) {
            Fail("PACKET_HEADER");
            return false;
        }
    }
    if (!Disc.Read(reinterpret_cast<unsigned char*>(&p) + Sector, p.Length - Sector)) return false;
    Partial = false;
    if (Crc(Crc(0, &p, 28), p.Payload, p.AudioBytes + p.VideoBytes) != p.Crc) {
        Fail("PACKET_CRC");
        return false;
    }
    Offset += p.Length;
    ++Next;
    if (Next == Total && Offset != Index) { Fail("STREAM_LENGTH"); return false; }
    if (p.Number < Target) return true;
    if (!Count && !Running) Base = p.AudioStart;
    if (!Audio.Queue(p.Payload, p.AudioBytes)) { Fail("SPU_QUEUE"); return false; }
    ++Count;
    if (Next == Total) Audio.Finish();
    return true;
}

void Ps1HvidPlayer::Show() {
    unsigned deadline = Current;
#if defined(PS1_SCENE_MODULES)
    // The authored renderer queues the copy after the next clear. Its image
    // becomes visible on the following flip. Budget those two NTSC fields
    // plus the previous decode time, without moving the SPU clock or dropping
    // a picture before its successor is actually due. Ignore outlier stalls.
    if (Running) {
        const unsigned work = DecodeUs + DmaUs;
        deadline += Rate / 30 + ((work < 66666 ? work : 66666) * Rate) / 1000000;
    }
#endif
    while (Count) {
        auto& p = Queue[Head];
        if (p.Pts > deadline && p.Number != Target) return;
        const bool late = Count > 1 && Queue[(Head + 1) % Capacity].Pts <= Current;
        Head = (Head + 1) % Capacity;
        --Count;
        if (late) {
            ++Dropped;
            continue;
        }
        Gpu.waitChainIdle();
        if (!Video.Decode(p.Payload + p.AudioBytes, p.VideoBytes, 320, 0)) return Fail("MDEC");
        DecodeUs = Video.DecodeUs;
        DmaUs = Video.DmaUs;
        Frames = p.Number;
        ++Displayed;
        ++WindowFrames;
        Image = true;
        DriftMs = (static_cast<int>(p.Pts) - static_cast<int>(Base + Audio.PlayedSamples())) * 1000 / static_cast<int>(Rate);
        return;
    }
}

void Ps1HvidPlayer::Update() {
    Disc.Pump();
    if (Stage == Phase::Inactive) return;
    if (Stage == Phase::Locate) {
        if (!Disc.Closed()) return;
        if (!Finding) {
            Finding = Reader.BeginFind(this, Name);
            return;
        }
        bool failed = false;
        if (!Reader.PollFind(this, File, failed)) return;
        Reader.Consume(this);
        Finding = false;
        if (failed || File.ByteLength < Sector * 2 + 16 || !Disc.Open(File.FirstSector, File.ByteLength))
            return Fail("ISO_OPEN");
        Stage = Phase::Header;
        ramsyscall_printf("HVID_OPEN %s lba=%u bytes=%u\n", Name, File.FirstSector, File.ByteLength);
    }
    if (Disc.Failed()) return Fail("CD");
    Buffered = Disc.Available();
    if (Stage == Phase::Header) {
        if (!Disc.Read(Scratch, Sector)) return;
        ramsyscall_printf("HVID_HEADER_READ\n");
        if (!Header()) return Fail("HEADER");
        Queue = static_cast<Packet*>(psyqo_malloc(Capacity * MaxPacket));
        if (!Queue) return Fail("PACKET_MEMORY");
        if (!Video.Open(Width, Height, Limit)) return Fail("VIDEO_OPEN");
        StartStream(Sector, 0);
    }
    if (Stage == Phase::Index) return ReadIndex();
    if (Stage != Phase::Stream || State != Status::Playing) return;
    // Limit catch-up work per render tick. An untrusted index cannot trigger an unbounded scan.
    for (unsigned i = 0; i < Capacity && ReadPacket(); ++i) {}
    if (State == Status::Faulted) return;
    AudioBuffered = Audio.BufferedBytes();
    if (!Running) {
        if (Count < Capacity && Next < Total) return;
        ramsyscall_printf("HVID_PREFILL frame=%u\n", Next);
        Current = Base;
        Show();
        if (State == Status::Faulted) return;
        ramsyscall_printf("HVID_VIDEO_READY\n");
        if (!Audio.Play()) return Fail("SPU_PLAY");
        Running = true;
        Window = Gpu.now();
        WindowBytes = Disc.Transferred();
        ramsyscall_printf("HVID_PLAY %ux%u fps=%u/%u frame=%u base=%u duration=%u\n",
                          Width, Height, Num, Den, Frames, Base, Duration);
        return;
    }
    const unsigned underruns = Audio.Underruns();
    if (underruns != LastUnderrun) {
        if (!AudioBuffered) return;
        Underruns += underruns - LastUnderrun;
        LastUnderrun = underruns;
        if (!Audio.Play()) return Fail("SPU_RESTART");
    }
    Current = Base + Audio.PlayedSamples();
    if (Current >= Duration) {
        Dropped += Count;
        Current = Duration;
        if (Loop) {
            ++Loops;
            Seek(0);
        } else {
            Close();
            State = Status::Finished;
        }
        return;
    }
    Show();
    const unsigned span = Gpu.now() - Window;
    if (span >= 1000000) {
        const unsigned transferred = Disc.Transferred();
        BytesPerSecond = static_cast<unsigned>(static_cast<unsigned long long>(transferred - WindowBytes) * 1000000 / span);
        VideoFps = (WindowFrames * 1000000 + span / 2) / span;
        WindowBytes = transferred;
        WindowFrames = 0;
        Window = Gpu.now();
    }
}

// A GP0(80h) copy is replayed for each display buffer until the audio clock advances to a new frame.
void Ps1HvidPlayer::FillCopy(unsigned* words) const {
    words[0] = 0x80000000;
    words[1] = 320;
    words[2] = (320 - Width) / 2 | (((240 - Height) / 2 + (Gpu.getParity() ? 256 : 0)) << 16);
    words[3] = Width | (Height << 16);
}

void Ps1HvidPlayer::Present() {
    if (!Image) return;
    unsigned words[4];
    FillCopy(words);
    Gpu.waitReady();
    for (unsigned word : words) Gpu.sendRaw(word);
}

} // namespace helengine::ps1
