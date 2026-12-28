// SPDX-License-Identifier: GPL-3.0-or-later
// SDK curve snapshots are in image-centred pixels. This fixed-size response
// graph is independent of the image's resolution: (-160,-100) to (160,100).
struct BezierMap{
 struct Pt {double x,y;};
 struct Segment {Pt a,b,c,d;};
 vector<Segment> pieces;
 string param;int lane=0;
 static double cubic(double a,double b,double c,double d,double t){
   double u=1-t;return u*u*u*a+3*u*u*t*b+3*u*t*t*c+t*t*t*d;
 }
 void import(const string&target,int index,const float*data,unsigned n,double span){
  if(n<2||n>1024||index<0||!isfinite(span)||span<=0)throw 75;
  param=target;lane=index;
  auto point=[&](int i)->Pt{
    const float* p=data+3*i;
    if(!isfinite(p[0])||!isfinite(p[1]))throw 75;
    return {(p[0]+160.)/320.*span,(p[1]+100.)/200.};
  };
  for(unsigned i=1;i<n;i++){
   int j=3*int(i);
   Segment e{point(j-2),point(j-1),point(j),point(j+1)};
   // The derivative is quadratic. Its minimum must be non-negative.
   double a=e.b.x-e.a.x,b=e.c.x-e.b.x,c=e.d.x-e.c.x,q=a-2*b+c;
   if(e.d.x-e.a.x<=1.e-7||min(a,c)<-1.e-7)throw 75;
   if(q>0&&a>b&&c>b&&a-(a-b)*(a-b)/q< -1.e-7)throw 75;
   pieces.push_back(e);
  }
 }
 double eval(double x) const {
    auto it=lower_bound(pieces.begin(),pieces.end(),x,[](const Segment&e,double v){return e.d.x<v;});
    if(it==pieces.end())it=pieces.end()-1;
    auto&[a,b,c,d]=*it;
    if(x<a.x)return a.y+(x-a.x)*(b.x-a.x>1.e-7?(b.y-a.y)/(b.x-a.x):0.);
    if(x>d.x)return d.y+(x-d.x)*(d.x-c.x>1.e-7?(d.y-c.y)/(d.x-c.x):0.);
    if(x==a.x)return a.y;if(x==d.x)return d.y;
    // Vector handles arrive as float32. Preserve the exact linear function
    // through collinear controls so integer retimes never fetch a phantom neighbour.
    double slope=(d.y-a.y)/(d.x-a.x);
    auto straight=[&](Pt p){return abs(p.y-(a.y+(p.x-a.x)*slope))<1e-7;};
    if(straight(b)&&straight(c))return a.y+(x-a.x)*slope;
    double lo=0,hi=1;
    for(int k=0;k<35;k++){double t=(lo+hi)*.5;if(cubic(a.x,b.x,c.x,d.x,t)<x)lo=t;else hi=t;}
    return cubic(a.y,b.y,c.y,d.y,.5*(lo+hi));
 }
};
static BezierMap response;
