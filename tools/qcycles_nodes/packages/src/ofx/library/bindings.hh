// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <fstream>
#include <cstdint>
#include <cmath>
#include <array>
#include <algorithm>
struct Binary {wstring path;array<unsigned char,32> pin;};
struct ClipPort {string socket,clip;unsigned width,view,required;double dt;bool absolute;};
struct Control {
 string socket,param;
 unsigned width,offset,mode,wire=0;
 double lo[4]{},hi[4]{},ref[4]{};
};
enum Mapping:unsigned{Real=0,Whole,Ratio,Delta,CurveLane,ViewIndex,TextIndex,AtTime,Press,Fit,Rgb,Layer,SampleX,AlphaPolicy,Encoding};
struct AuxOut{string socket,param;unsigned component;};
struct Binding{
 string effect,id,curve,button;
 unsigned bundle,index,major,minor,frame,last,views,gpu,identity,continuous,canvas;
 double xspan;
 vector<ClipPort> clips;
 vector<Control> controls;
 vector<AuxOut> outputs;
 vector<map<string,string>> presets;
 map<string,vector<double>> values;
};
static vector<Binary> binaries;
static vector<Binding> bindings;
static string key_storage;
static const char *read_bindings() noexcept{
 try{
  ifstream f("loader.dat",ios::binary);
  f.exceptions(ios::badbit|ios::failbit);
  auto u=[&](unsigned max)->unsigned{unsigned v;f.read((char*)&v,4);if(v>max)throw 1;return v;};
  auto str=[&](size_t max=512)->string{string v(u((unsigned)max),0);if(v.size())f.read(v.data(),v.size());if(v.find('\0')!=string::npos)throw 1;return v;};
  auto s=[&](){auto v=str();if(v.empty())throw 1;return v;};
  auto d=[&](){double v;f.read((char*)&v,8);if(!isfinite(v))throw 1;return v;};
  if(s()!="QXOFX2.8")throw 1;
  string key=s();
  vector<Binary> sources(u(64));if(sources.empty())throw 1;
  for(auto& a:sources){
   auto&path=a.path;path.resize(u(32000));f.read((char*)path.data(),2*path.size());
   if(path.size()<7||path[1]!=L':'||path[2]!=L'\\'||path.find(L'\0')!=wstring::npos)throw 1;
   f.read((char*)a.pin.data(),32);
  }
  vector<Binding> list(u(4096));
  if(list.empty())throw 1;
  for(auto& b:list){
   b.effect=s();b.id=s();b.bundle=u(unsigned(sources.size()-1));b.index=u(4095);b.major=u(~0u);b.minor=u(~0u);
   b.frame=u(1000000);b.last=u(1000000);b.views=u(2);b.gpu=u(5);b.identity=u(1);b.continuous=u(1);b.canvas=u(2);
   b.curve=str();b.xspan=d();b.button=str();
   if(!b.views||!b.frame||b.last<b.frame||b.xspan<=0)throw 1;
   b.clips.resize(u(128));
   if(b.clips.empty()!=(b.canvas==2))throw 1;
   for(auto&c:b.clips){c.socket=s();c.clip=s();c.width=u(4);c.view=u(1);c.required=u(1);c.dt=d();c.absolute=u(1)!=0;
    if((c.width!=1&&c.width!=4)||c.view>=b.views||c.dt+b.frame<1||c.dt+b.frame>b.last)throw 1;}
   for(unsigned i=u(512);i>0;--i){
    auto name=s();vector<double> v(u(4));if(v.empty())throw 1;for(double&x:v)x=d();b.values.emplace(name,v);
   }
   b.controls.resize(u(512));
   for(auto& c:b.controls){
    c.socket=s();c.param=s();c.width=u(4);c.offset=u(3);c.mode=u(Encoding);
    if(b.canvas)c.wire=u(20);
    if(c.wire&&((c.wire!=12&&c.wire!=13&&c.wire!=20)||c.width!=1))throw 1;
    if((c.width!=1&&c.width!=3&&c.width!=4)||(c.mode>=CurveLane&&c.width!=1))throw 1;
    if(c.mode<CurveLane&&c.width+c.offset>b.values.at(c.param).size())throw 1;
    for(unsigned i=0;i<c.width;i++){c.lo[i]=d();c.hi[i]=d();c.ref[i]=d();if(c.lo[i]>c.hi[i])throw 1;}
   }
   b.outputs.resize(u(32));
   if(b.canvas&&(b.gpu||b.identity||!b.curve.empty()||!b.outputs.empty()||!b.button.empty()))throw 1;
   for(auto& o:b.outputs){o.socket=s();o.param=s();o.component=u(3);}
   b.presets.resize(u(64));
   for(auto& preset:b.presets)for(unsigned k=u(32);k>0;k--){
      auto name=s();auto text=str(65536);preset.emplace(name,text);
   }
  }
  if(f.peek()!=char_traits<char>::eof())throw 1;
  key_storage=key;bindings.swap(list);binaries.swap(sources);return key_storage.c_str();
 }catch(...){bindings.clear();binaries.clear();return "invalid";}
}
static const char* package_key=read_bindings();
