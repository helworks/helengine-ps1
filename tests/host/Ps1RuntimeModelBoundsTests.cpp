#include "platform/ps1/rendering/Ps1RuntimeModel.hpp"
#include "ModelAsset.hpp"
#include <cstddef>
#include <cstdlib>
#include <cstdio>
#include <new>
#include <limits>
using namespace helengine::ps1;
namespace {std::size_t live=0,total=0;struct alignas(std::max_align_t) Header {std::size_t Bytes;};}
void* operator new[](std::size_t bytes) {auto* h=static_cast<Header*>(std::malloc(sizeof(Header)+bytes));if(!h)throw std::bad_alloc();h->Bytes=bytes;live+=bytes;total+=bytes;return h+1;}
void operator delete[](void* p) noexcept {if(p){auto* h=static_cast<Header*>(p)-1;live-=h->Bytes;std::free(h);}}
void operator delete[](void* p,std::size_t) noexcept {operator delete[](p);}
int main() {
    float3 positions[513],normals[513];float2 uvs[513];std::uint16_t indices[3075];
    for(int i=0;i<513;++i){positions[i]={float(i%3)*0.25f,float(i%5)*0.1f,0};normals[i]={0,0,1};uvs[i]={0,0};}
    for(int i=0;i<3075;++i)indices[i]=static_cast<std::uint16_t>(i%3);
    Array<float3> p{positions,325},n{normals,325};Array<float2> u{uvs,325};Array<std::uint16_t> ix{indices,1728};
    ModelAsset asset;asset.Positions=&p;asset.Normals=&n;asset.TexCoords=&u;asset.Indices16=&ix;
    Ps1RuntimeModel model;
    if(!model.Initialize(&asset)){std::puts("FAIL authored sphere325/1728 rejected");return 1;}
    if(model.VertexCount()!=325||model.IndexCount()!=1728||total!=9956||live!=9956)return 2;
    // Converted streams own their storage; later asset changes cannot alter GPU geometry.
    positions[0].X=10;normals[0].Z=0;indices[0]=2;uvs[0].X=1;
    if(model.GteVertices()[0]!=0||model.GteNormals()[2]!=4096||model.Indices()[0]!=0||model.TextureCoordinates()[0].U!=0)return 3;
    model.Dispose();if(live!=0)return 4;model.Dispose();if(live!=0)return 5;
    p.Length=n.Length=u.Length=512;ix.Length=3072;
    if(!model.Initialize(&asset))return 6;
    model.Dispose();if(live!=0)return 7;
    p.Length=n.Length=u.Length=513;if(model.Initialize(&asset)||live!=0)return 8;
    p.Length=n.Length=u.Length=325;ix.Length=3075;if(model.Initialize(&asset)||live!=0)return 9;
    ix.Length=1727;if(model.Initialize(&asset)||live!=0)return 10;
    ix.Length=1728;indices[0]=325;if(model.Initialize(&asset)||live!=0)return 11;
    indices[0]=0;positions[0].X=1000;if(model.Initialize(&asset)||live!=0)return 12;
    positions[0].X=std::numeric_limits<float>::infinity();if(model.Initialize(&asset)||live!=0)return 13;
    std::puts("PASS actual RuntimeModel sphere325/1728 owns9956bytes; bounded512/3072; invalid index, triangle count, GTE range and finite guards; dispose releases all");
}
