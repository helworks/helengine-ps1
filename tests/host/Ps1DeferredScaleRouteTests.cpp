#include "platform/ps1/rendering/Ps1CameraClip.hpp"
#include <cmath>
#include <cstdio>
using namespace helengine::ps1;
namespace {
bool UsesOriginalVertices(const Ps1GtePose& pose,const Ps1ClipVertex (&input)[3],bool objectSafe,
                          float m_nearDepth,float m_farDepth) {
#include "authored-route.inc"
    return safe;
}
}
int main() {
    Ps1AuthoredTransform camera{};camera.Position={0,0,10};camera.Orientation.W=1;camera.Scale={1,1,1};
    const std::int16_t vertices[3][3]={{-4,-4,0},{4,-4,0},{0,4,0}};
    const float scales[]={1,8,12,24,-12};
    for(float scale:scales) {
        Ps1AuthoredTransform object{};object.Orientation.W=1;object.Scale={scale,scale,scale};Ps1GtePose pose{};
        if(!Ps1AuthoredProjection::TryBuildPose(camera,object,1,1.0471975512f,pose))return 2;
        Ps1ClipVertex input[3];
        for(unsigned i=0;i<3;++i) {
            input[i]=Ps1CameraClip::Transform(pose,vertices[i]);
            // This fixture stays wholly inside both the frustum and signed GTE coordinates.
            if(!Ps1CameraClip::Inside(input[i],0.1f*Ps1AuthoredProjection::UnitsPerEngineUnit,100*Ps1AuthoredProjection::UnitsPerEngineUnit,float(pose.ProjectionDistance))||input[i].Z>32760)return 3;
        }
        const bool original=UsesOriginalVertices(pose,input,Ps1CameraClip::WhollyGteSafe(pose,0.1f*Ps1AuthoredProjection::UnitsPerEngineUnit,100*Ps1AuthoredProjection::UnitsPerEngineUnit),0.1f*Ps1AuthoredProjection::UnitsPerEngineUnit,100*Ps1AuthoredProjection::UnitsPerEngineUnit);
        if(original!=(scale==1)) {
            std::printf("FAIL original-vertex route=%d for authored scale %.0f (deferred %.0f)\n",original,scale,pose.VertexScale);return 1;
        }
        // Camera-space normalized emission must preserve the authored projected triangle.
        const float factor=Ps1CameraClip::Normalization(input[0].Z,input[0].Z,float(pose.ProjectionDistance));
        for(unsigned i=0;i<3;++i) {
            std::int16_t gte[3];if(!Ps1CameraClip::ToGte(input[i],factor,gte))return 4;
            const double actualX=double(gte[0])*pose.ProjectionDistance/gte[2];
            const double expectedX=double(vertices[i][0])*scale*pose.ProjectionDistance/(10*Ps1AuthoredProjection::UnitsPerEngineUnit);
            if(std::fabs(actualX-expectedX)>0.6)return 5;
        }
    }
    std::puts("PASS actual renderer route preserves deferred scale8/12/24/-12 for wholly-inside triangles; unit control retains original GTE route");
}
