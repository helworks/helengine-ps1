#include "platform/ps1/rendering/Ps1AuthoredLighting.hpp"
#include <cmath>
#include <cstdio>
#include <limits>
using namespace helengine::ps1;
namespace {
Ps1Quaternion Orientation(double yaw,double pitch) {
    return {float(std::cos(yaw/2)*std::sin(pitch/2)),float(std::sin(yaw/2)*std::cos(pitch/2)),
            float(-std::sin(yaw/2)*std::sin(pitch/2)),float(std::cos(yaw/2)*std::cos(pitch/2))};
}
int Fail(const char* why) { std::printf("FAIL %s\n",why); return 1; }
}
int main() {
    Ps1AuthoredTransform camera{}; camera.Orientation=Orientation(-0.31,0.19);camera.Scale={1,1,1};
    Ps1AuthoredTransform object{};object.Orientation=Orientation(0.37,-0.22);object.Scale={4,1,0.1f};
    Ps1DirectionalLight light{{0.2f,-0.7f,-0.6f},{1,0.7f,0.4f},0.8f};
    const double lightLength=std::sqrt(0.2*0.2+0.7*0.7+0.6*0.6);
    Ps1GteLighting base{};
    if(!Ps1AuthoredLighting::TryBuild(camera,&light,1,{0,0,0},base))return Fail("base light");
    const Ps1Vector3 scales[]={{4,1,0.1f},{-4,1,0.1f},{4,-1,-0.1f},{0.00001f,2,3},{2,2,2},{-2,-2,-2},{1e-35f,1e35f,0.1f}};
    const std::int16_t normals[][3]={{2896,2896,0},{2365,2365,2365},{4096,0,0},{0,4096,0},{0,0,-4096}};
    for(auto scale:scales) {
        object.Scale=scale;Ps1GteLighting lighting=base;
        if(!Ps1AuthoredLighting::TryBuildObjectLightMatrix(base,camera,object,lighting.LightMatrix))return Fail("non-uniform matrix acceptance");
        for(auto& normal:normals) {
            std::int16_t actual[3];
            if(!Ps1AuthoredLighting::TryScaleNormal(normal,scale,actual))return Fail("normalized inverse scale");
            double nx=double(normal[0])/scale.X,ny=double(normal[1])/scale.Y,nz=double(normal[2])/scale.Z;
            const double length=std::sqrt(nx*nx+ny*ny+nz*nz);nx/=length;ny/=length;nz/=length;
            const double expected[3]={nx,ny,nz};
            double norm=0;
            for(int i=0;i<3;++i) {
                if(std::fabs(actual[i]/4096.0-expected[i])>0.0006)return Fail("normal differs from independent double reference");
                if(actual[i]<-4096||actual[i]>4096)return Fail("normal leaves bounded GTE 4.12");
                norm+=actual[i]/4096.0*(actual[i]/4096.0);
            }
            if(std::fabs(norm-1)>0.001)return Fail("normal not unit length");
            // Independent world rotation: first X pitch, then Y yaw. Camera must cancel from light dot normal.
            const double py=std::cos(-0.22)*ny-std::sin(-0.22)*nz;
            const double pz=std::sin(-0.22)*ny+std::cos(-0.22)*nz;
            const double wx=std::cos(0.37)*nx+std::sin(0.37)*pz;
            const double wz=-std::sin(0.37)*nx+std::cos(0.37)*pz;
            double diffuse=-(wx*0.2+py*(-0.7)+wz*(-0.6))/lightLength;if(diffuse<0)diffuse=0;
            float r,g,b;Ps1AuthoredLighting::ShadeReference(lighting,actual,255,128,64,r,g,b);
            if(std::fabs(r-255*0.8*diffuse)>0.8||std::fabs(g-128*0.7*0.8*diffuse)>0.8||std::fabs(b-64*0.4*0.8*diffuse)>0.8)return Fail("world-light analytic shade parity");
        }
    }
    const float invalid[]={0,std::numeric_limits<float>::infinity(),std::numeric_limits<float>::quiet_NaN()};
    for(float bad:invalid)for(int axis=0;axis<3;++axis) {
        Ps1Vector3 scale{1,1,1};if(axis==0)scale.X=bad;else if(axis==1)scale.Y=bad;else scale.Z=bad;object.Scale=scale;
        std::int16_t out[3],matrix[3][3];
        if(Ps1AuthoredLighting::TryScaleNormal(normals[0],scale,out))return Fail("invalid scale normal accepted");
        if(Ps1AuthoredLighting::TryBuildObjectLightMatrix(base,camera,object,matrix))return Fail("invalid scale matrix accepted");
    }
    const std::int16_t zero[3]={0,0,0};std::int16_t out[3];
    if(Ps1AuthoredLighting::TryScaleNormal(zero,{1,2,3},out)||Ps1AuthoredLighting::TryScaleNormal(nullptr,{1,2,3},out))return Fail("invalid normal accepted");
    const std::int16_t oversized[3]={4097,0,0};
    if(Ps1AuthoredLighting::TryScaleNormal(oversized,{1,1,1},out))return Fail("oversized cooked normal accepted");
    std::puts("PASS non-uniform, mirrored and thin scale lighting; independent normalized inverse-transpose shade; bounded normals; invalid guards");
}
