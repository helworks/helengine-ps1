#pragma once
#include "TestReal.hpp"
struct RealMath {static TestReal Sqrt(TestReal value){return std::sqrt(value.Value);}};
struct RealEvaluation {static bool IsFinite(TestReal value){return std::isfinite(value.Value);}};
