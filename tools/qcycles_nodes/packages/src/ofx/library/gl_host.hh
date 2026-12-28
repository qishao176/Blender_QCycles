// SPDX-License-Identifier: GPL-3.0-or-later
// Private, hidden WGL context. OpenGL calls stay inside the OFX child.
// Only RGBA32F render targets, full-frame 2D textures and square pixels.
#include <GL/gl.h>
#pragma comment(lib,"opengl32.lib")
#pragma comment(lib,"user32.lib")
#pragma comment(lib,"gdi32.lib")
static constexpr GLenum FB=0x8D40,COLOR0=0x8CE0,COMPLETE=0x8CD5,RGBA32F=0x8814,ELAPSED=0x88BF,QUERY_RESULT=0x8866;
static constexpr auto contextKey="NatronOfxImageEffectPropOpenGLContextData";

static unsigned long long elapsedNs=0;
static unsigned texturesIn=0,texturesOut=0;
static string renderer;
struct GLContext{
 HWND win=nullptr;HDC dc=nullptr;HGLRC ctx=nullptr;
 GLuint result=0,fbo=0,timer=0,spare=0;
 bool reuse=false;
 unsigned reuseHits=0;
 int lastW=0,lastH=0;
 void (APIENTRY *clearImage)(GLuint,GLint,GLenum,GLenum,const void*)=nullptr;
 // Only texture storage is cached. OFX texture handles expire on release.
 bool hasBlocks()const{return result||spare;}
 void freeBlocks(){
   if(result)glDeleteTextures(1,&result);
   if(spare)glDeleteTextures(1,&spare);
   result=spare=0;lastW=lastH=0;
 }
 void release(GLuint id){
   if(reuse&&!spare)spare=id;
   else glDeleteTextures(1,&id);
 }
 void (APIENTRY *gen)(GLsizei,GLuint*)=nullptr;
 void (APIENTRY *bind)(GLenum,GLuint)=nullptr;
 void (APIENTRY *unmake)(GLsizei,const GLuint*)=nullptr;
 void (APIENTRY *attach)(GLenum,GLenum,GLenum,GLuint,GLint)=nullptr;
 GLenum (APIENTRY *status)(GLenum)=nullptr;
 void (APIENTRY *genQueries)(GLsizei,GLuint*)=nullptr;
 void (APIENTRY *beginQuery)(GLenum,GLuint)=nullptr;
 void (APIENTRY *endQuery)(GLenum)=nullptr;
 void (APIENTRY *queryValue)(GLuint,GLenum,unsigned long long*)=nullptr;
 void (APIENTRY *deleteQueries)(GLsizei,const GLuint*)=nullptr;
 struct Texture:Props{Texture(const Props& p):Props(p){}GLuint index=0;bool own=false;};
 map<PS,unique_ptr<Texture>> handles;
 template<class T>void proc(T&target,const char*name){
   auto p=wglGetProcAddress(name);if(!p||(uintptr_t)p<4||p==(PROC)-1)throw 72;
   target=reinterpret_cast<T>(p);
 }
 static void check(){auto error=glGetError();if(error==GL_OUT_OF_MEMORY)throw kOfxStatGPUOutOfMemory;if(error!=GL_NO_ERROR){logline("gl_error ",unsigned(error));throw 73;}}
 void create(){
   if(ctx)return;
   WNDCLASSW cls{};cls.style=CS_OWNDC;cls.lpfnWndProc=DefWindowProcW;cls.hInstance=GetModuleHandleW(nullptr);
   cls.lpszClassName=L"QXOFXPrivateGLSurface";
   if(!RegisterClassW(&cls))throw 72;
   win=CreateWindowExW(0,cls.lpszClassName,L"",WS_POPUP,0,0,16,16,nullptr,nullptr,cls.hInstance,nullptr);
   if(!win||!(dc=GetDC(win)))throw 72;
   PIXELFORMATDESCRIPTOR format{};format.nSize=sizeof(format);format.nVersion=1;
   format.dwFlags=PFD_DRAW_TO_WINDOW|PFD_SUPPORT_OPENGL|PFD_DOUBLEBUFFER;format.iPixelType=PFD_TYPE_RGBA;
   format.cColorBits=32;format.cAlphaBits=8;format.iLayerType=PFD_MAIN_PLANE;
   int choice=ChoosePixelFormat(dc,&format);
   PIXELFORMATDESCRIPTOR actual{};
   if(!choice||!DescribePixelFormat(dc,choice,sizeof(actual),&actual)||(actual.dwFlags&PFD_GENERIC_FORMAT)||
      !SetPixelFormat(dc,choice,&actual)||!(ctx=wglCreateContext(dc))||!wglMakeCurrent(dc,ctx))throw 72;
   if(!glGetString(GL_RENDERER))throw 72;
   renderer=(const char*)glGetString(GL_RENDERER);
   logline("gl_renderer ",renderer);logline("gl_version ",(const char*)glGetString(GL_VERSION));
   if(renderer.find("llvmpipe")!=string::npos||renderer.find("softpipe")!=string::npos||renderer.find("GDI Generic")!=string::npos)throw 72;
   GLint limit=0;glGetIntegerv(GL_MAX_TEXTURE_SIZE,&limit);if(limit<max(W,Y))throw 72;
   proc(gen,"glGenFramebuffers");proc(bind,"glBindFramebuffer");proc(unmake,"glDeleteFramebuffers");
   proc(attach,"glFramebufferTexture2D");proc(status,"glCheckFramebufferStatus");
   proc(genQueries,"glGenQueries");proc(beginQuery,"glBeginQuery");proc(endQuery,"glEndQuery");
   proc(queryValue,"glGetQueryObjectui64v");proc(deleteQueries,"glDeleteQueries");
   gen(1,&fbo);genQueries(1,&timer);check();
#ifdef QX_WORKER
   reuse=!GetEnvironmentVariableW(L"QX_OFX_NO_REUSE",nullptr,0);
   if(reuse){
    auto fn=wglGetProcAddress("glClearTexImage");
    if(fn&&(uintptr_t)fn>3&&fn!=(PROC)-1)clearImage=reinterpret_cast<decltype(clearImage)>(fn);
   }
#endif
 }
 GLuint alloc(const void*p,bool output=false){
   GLuint&saved=output?result:spare;
   GLuint id=saved;saved=0;
   bool hit=id&&glIsTexture(id);
   if(!hit)glGenTextures(1,&id);
   glBindTexture(GL_TEXTURE_2D,id);
   if(hit){
    GLint w=0,h=0,f=0;
    glGetTexLevelParameteriv(GL_TEXTURE_2D,0,GL_TEXTURE_WIDTH,&w);
    glGetTexLevelParameteriv(GL_TEXTURE_2D,0,GL_TEXTURE_HEIGHT,&h);
    glGetTexLevelParameteriv(GL_TEXTURE_2D,0,GL_TEXTURE_INTERNAL_FORMAT,&f);
    hit=(w==W&&h==Y&&f==RGBA32F);
    if(hit)++reuseHits;
   }
   glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_LINEAR);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_LINEAR);
   glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,0x812F);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,0x812F);
   glPixelStorei(GL_UNPACK_ALIGNMENT,4);glPixelStorei(GL_UNPACK_ROW_LENGTH,0);
   glPixelStorei(GL_UNPACK_SKIP_PIXELS,0);glPixelStorei(GL_UNPACK_SKIP_ROWS,0);
   if(output&&clearImage){
    // Poison the entire float texture on-device. A discarded pixel must
    // never turn into a pixel from the preceding frame.
    if(!hit)glTexImage2D(GL_TEXTURE_2D,0,RGBA32F,W,Y,0,GL_RGBA,GL_FLOAT,nullptr);
    const float bad=numeric_limits<float>::quiet_NaN();
    const GLfloat rgba[4]={bad,bad,bad,bad};check();
    clearImage(id,0,GL_RGBA,GL_FLOAT,rgba);
   }else if(hit)glTexSubImage2D(GL_TEXTURE_2D,0,0,0,W,Y,GL_RGBA,GL_FLOAT,p);
   else glTexImage2D(GL_TEXTURE_2D,0,RGBA32F,W,Y,0,GL_RGBA,GL_FLOAT,p);
   glBindTexture(GL_TEXTURE_2D,0);check();return id;
 }
 void start(const float*p){
   if(!ctx||ctx!=wglGetCurrentContext())throw 72;
   check();reuseHits=0;
   if(!reuse||lastW!=W||lastH!=Y)freeBlocks();
   lastW=W;lastH=Y;
   result=alloc(p,true);bind(FB,fbo);attach(FB,COLOR0,GL_TEXTURE_2D,result,0);
   if(status(FB)!=COMPLETE)throw 73;
   glDrawBuffer(COLOR0);glReadBuffer(COLOR0);glViewport(0,0,W,Y);
   glDisable(GL_BLEND);glDisable(GL_DEPTH_TEST);glDisable(GL_SCISSOR_TEST);
   glMatrixMode(GL_PROJECTION);glLoadIdentity();glOrtho(0,W,0,Y,-1,1);glMatrixMode(GL_MODELVIEW);glLoadIdentity();
   texturesIn=texturesOut=0;check();beginQuery(ELAPSED,timer);
 }
 void finish(float*p){
   endQuery(ELAPSED);queryValue(timer,QUERY_RESULT,&elapsedNs);check();
   if(!texturesOut||!handles.empty())throw 74;
   bind(FB,fbo);attach(FB,COLOR0,GL_TEXTURE_2D,result,0);
   glReadBuffer(COLOR0);glPixelStorei(GL_PACK_ALIGNMENT,4);glPixelStorei(GL_PACK_ROW_LENGTH,0);
   glPixelStorei(GL_PACK_SKIP_ROWS,0);glPixelStorei(GL_PACK_SKIP_PIXELS,0);
   glReadPixels(0,0,W,Y,GL_RGBA,GL_FLOAT,p);check();
   attach(FB,COLOR0,GL_TEXTURE_2D,0,0);check();
   logline("gpu_ns ",elapsedNs," textures ",texturesIn," ",texturesOut);
 }
 ~GLContext(){
   if(ctx){
    if(ctx==wglGetCurrentContext()){
      freeBlocks();
      if(fbo)unmake(1,&fbo);
      if(timer)deleteQueries(1,&timer);
      wglMakeCurrent(nullptr,nullptr);
    }wglDeleteContext(ctx);
   }
   if(win){if(dc)ReleaseDC(win,dc);DestroyWindow(win);}
 }
};
static GLContext glctx;
static OfxImageEffectOpenGLRenderSuiteV1 glsuite={
 [](C h,double t,const char*format,const OfxRectD*r,PS*tex)->int{
   if(!tex||!h||!glActive||glctx.ctx!=wglGetCurrentContext())return 9;
   *tex=nullptr;if(format&&strcmp(format,kOfxBitDepthFloat))return 7;
   PS im=nullptr;
   int st=fetchFrame(h,t,r,&im);if(st)return st;
   try{
     auto& c=*(Clip*)h;
     if(c.getStringProperty(kOfxImageEffectPropComponents)!=kOfxImageComponentRGBA)return 7;
     auto entry=make_unique<GLContext::Texture>(c.img);
     if(c.name=="Output"){entry->index=glctx.result;texturesOut++;}
     else{
       void* pixels=nullptr;if(raw->propGetPointer(im,kOfxImagePropData,0,&pixels)||!pixels)return 9;
       entry->index=glctx.alloc(pixels);entry->own=true;texturesIn++;
     }
     entry->ptr(kOfxImagePropData,nullptr);
     entry->i(kOfxImageEffectPropOpenGLTextureIndex,entry->index);entry->i(kOfxImageEffectPropOpenGLTextureTarget,GL_TEXTURE_2D);
     *tex=entry->getHandle();glctx.handles.emplace(*tex,move(entry));
     logline("texture ",c.name," ",W," ",Y);return 0;
   }catch(int x){return x==kOfxStatGPUOutOfMemory?x:kOfxStatGLRenderFailed;}catch(...){return kOfxStatGLRenderFailed;}
 },
 [](PS h)->int{auto it=glctx.handles.find(h);if(it==glctx.handles.end())return 9;
   if(it->second->own)glctx.release(it->second->index);
   glctx.handles.erase(it);return 0;},
 []()->int{return 1;}
};
