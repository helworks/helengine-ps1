#pragma once
#include <cassert>
#include <cstdlib>
#include <source_location>
#include <cstdio>
#undef assert
inline void assert(bool value, std::source_location loc=std::source_location::current()) { if (!value) { std::fprintf(stderr,"ASSERT %s:%u\n",loc.file_name(),loc.line());std::abort(); } }
#include <cstdint>
#include <vector>
#include <functional>
namespace psyqo {
union Color { struct { std::uint8_t r,g,b,pad; }; std::uint32_t packed; };
namespace Prim { struct Triangle { std::uint32_t Payload[4]{}; }; struct GouraudTriangle { std::uint32_t Payload[6]{}; }; struct GouraudTexturedTriangle {}; struct TexturedQuad {}; struct FastFill { Color ColorValue{}; }; }
namespace Fragments { template<class T> struct SimpleFragment { std::uint32_t Tag = 0; T primitive; }; }
template<unsigned N> struct OrderingTable {
    std::vector<const void*> Packets;
    std::vector<int> Buckets;
    std::vector<const void*> Insertions;
    void clear(){Packets.clear();Buckets.clear();Insertions.clear();}
    // PSYQo inserts at the head of each bucket; these fixtures use one bucket per camera.
    template<class T> void insert(T& value,int bucket){Packets.insert(Packets.begin(), &value);Insertions.push_back(&value);Buckets.push_back(bucket);}
};
namespace Kernel { inline void assert(bool value,const char*){::assert(value);} }
struct GPU {
    struct Call { bool Clear; const void* Address; std::uint32_t Color; unsigned Packets; std::vector<const void*> ExecutionOrder; };
    std::vector<Call> Calls;
    unsigned Waits = 0;
    std::function<void()> OnWait;
    void waitChainIdle(){++Waits;if(OnWait) OnWait();}
    void getNextClear(Prim::FastFill& fill,Color color){fill.ColorValue=color;}
    void chain(Fragments::SimpleFragment<Prim::FastFill>& fill){Calls.push_back({true,&fill,fill.primitive.ColorValue.packed,0,{}});}
    template<unsigned N> void chain(OrderingTable<N>& table){Calls.push_back({false,&table,0,static_cast<unsigned>(table.Packets.size()),table.Packets});}
};
}
