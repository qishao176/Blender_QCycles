// SPDX-License-Identifier: GPL-3.0-or-later
// One OFX instance per render. Curves are static in that instance, and the
// Blender graph supplies a fresh, animatable set of ordinates for each request.
using Knot=pair<double,double>;
using Line=vector<Knot>;
static Line* lineOf(H h,int idx){
 if(!h||idx<0||idx>=128)return nullptr;
 auto p=(Param*)h;
 if(!p->isCurve||idx>=p->getIntProperty(kOfxParamPropParametricDimension))return nullptr;
 return &p->lines[idx];
}
static int insertPoint(H h,int idx,double x,double y,bool key){
 auto* l=lineOf(h,idx);
 if(!l||!isfinite(x)||!isfinite(y))return kOfxStatErrBadIndex;
 if(key)return kOfxStatErrUnsupported;
 auto it=lower_bound(l->begin(),l->end(),x,[](const Knot&k,double x){return k.first<x;});
 if(it!=l->end()&&it->first==x)it->second=y;
 else if(l->size()>=4096)return kOfxStatErrMemory;
 else l->insert(it,{x,y});
 return 0;
}
static double evaluate(const Line&l,double x){
 if(l.empty())return x;
 if(l.size()==1)return l[0].second;
 auto r=lower_bound(l.begin(),l.end(),x,[](const Knot&k,double x){return k.first<x;});
 if(r==l.begin())++r;
 if(r==l.end())--r;
 auto a=r-1;
 return a->second+(x-a->first)*(r->second-a->second)/(r->first-a->first);
}
static OfxParametricParameterSuiteV1 parametrics={
 [](H h,int i,double,double x,double*v)->int{auto l=lineOf(h,i);if(!l||!isfinite(x)||!v)return 10;*v=((Param*)h)->bezierLane==i?response.eval(x):evaluate(*l,x);return 0;},
 [](H h,int i,double,int*v)->int{auto l=lineOf(h,i);if(!l||!v)return 10;*v=(int)l->size();return 0;},
 [](H h,int i,double,int n,double*x,double*y)->int{auto l=lineOf(h,i);if(!l||!x||!y||size_t(n)>=l->size())return 10;*x=l->at(n).first;*y=l->at(n).second;return 0;},
 [](H h,int i,double,int n,double x,double y,bool key)->int{auto l=lineOf(h,i);if(!l||size_t(n)>=l->size()||!isfinite(x)||!isfinite(y))return 10;
  if(key)return 5;l->erase(l->begin()+n);return insertPoint(h,i,x,y,false);},
 [](H h,int i,double,double x,double y,bool key)->int{return insertPoint(h,i,x,y,key);},
 [](H h,int i,int n)->int{auto l=lineOf(h,i);if(!l||size_t(n)>=l->size())return 10;l->erase(l->begin()+n);return 0;},
 [](H h,int i)->int{auto l=lineOf(h,i);if(!l)return 10;l->clear();return 0;}
};
static string hx(const string&s){
 string result="x";const char*tab="0123456789abcdef";
 for(unsigned char c:s){result+=tab[c>>4];result+=tab[c&15];}return result;
}
static string field(Props&p,const char*k,int i=0){
 return p.getDimension(k)>i?p.getStringProperty(k,i):"";
}
static void metadata(Param&p,const string&n){
 string id=hx(n);
 stringstream line;line.precision(17);
 line<<"meta "<<id<<" "<<hx(field(p,kOfxParamPropType))<<" "<<hx(field(p,kOfxPropLabel))<<" "
     <<hx(field(p,kOfxParamPropParent))<<" "<<p.getIntProperty(kOfxParamPropSecret)<<" "<<p.getIntProperty(kOfxParamPropEnabled)
     <<" "<<hx(field(p,kOfxParamPropDoubleType))<<" "<<hx(field(p,kOfxParamPropDefaultCoordinateSystem))
     <<" "<<p.order<<" "<<hx(field(p,kOfxParamPropHint).substr(0,300));
 logline(line.str());
 if(p.kind==eDouble||p.kind==eInt){
   for(int j=0;j<p.dim;j++){
    stringstream v;v.precision(17);
    v<<"value "<<id<<" "<<j<<" "<<hx(field(p,kOfxParamPropDimensionLabel,j));
    for(auto k:{kOfxParamPropDefault,kOfxParamPropMin,kOfxParamPropMax,kOfxParamPropDisplayMin,kOfxParamPropDisplayMax})
      v<<" "<<(p.kind==eDouble?p.getDoubleProperty(k,j):double(p.getIntProperty(k,j)));
    logline(v.str());
   }
   for(int j=0;j<p.getDimension(kOfxParamPropChoiceOption);j++)logline("choice ",id," ",j," ",hx(field(p,kOfxParamPropChoiceOption,j)));
 }
 if(p.isCurve){
   for(int j=0;j<p.getIntProperty(kOfxParamPropParametricDimension);j++){
    auto l=lineOf((H)&p,j);if(!l)throw 61;
    stringstream v;v.precision(17);
    v<<"line "<<id<<" "<<j<<" "<<hx(field(p,kOfxParamPropDimensionLabel,j));
    for(auto&[x,y]:*l)v<<" "<<x<<" "<<y;
    logline(v.str());
   }
 }
}
