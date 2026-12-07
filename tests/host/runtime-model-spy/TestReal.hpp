#pragma once
#include <cmath>
struct TestReal { float Value; TestReal(float value=0):Value(value){} float ToSingle() const{return Value;} operator float()const{return Value;} };
inline TestReal operator*(TestReal a,TestReal b){return a.Value*b.Value;}
inline TestReal operator+(TestReal a,TestReal b){return a.Value+b.Value;}
