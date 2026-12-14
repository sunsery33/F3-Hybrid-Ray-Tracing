// Full-size GL readback adapted from openarena_gi_comparison/test/capture.cpp.
// Test-only ReShade add-on. The game runs normally when OA_COMPARE_CAPTURE is unset.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <GL/gl.h>
#include <cstdlib>
#include <algorithm>
#include <reshade.hpp>
#include <vector>
#include <cstdio>
namespace api=reshade::api;
static char destination[MAX_PATH]{};
static int frame=0;
static bool capture=false;
static unsigned stride=40, burst=1;
static void start(api::effect_runtime*) {
    if(!GetEnvironmentVariableA("OA_COMPARE_CAPTURE",destination,MAX_PATH)) destination[0]=0;
    frame=0; capture=false; char option[16]{};
    if(GetEnvironmentVariableA("F3_COMPARE_STEP",option,sizeof(option))) stride=std::max(1,atoi(option));
    if(GetEnvironmentVariableA("F3_COMPARE_BURST",option,sizeof(option))) burst=std::max(1,atoi(option));
}
static void save(api::effect_runtime *rt,const char *stage){
    uint32_t w,h; rt->get_screenshot_width_and_height(&w,&h);
    if(w!=1280 || h!=720) return;
    static std::vector<unsigned char> rgb(1280*720*3);
    using BindFn=void(APIENTRY *)(GLenum,GLuint);
    static auto bindFbo=reinterpret_cast<BindFn>(wglGetProcAddress("glBindFramebuffer"));
    static auto bindBuffer=reinterpret_cast<BindFn>(wglGetProcAddress("glBindBuffer"));
    if(!bindFbo || !bindBuffer) return;
    GLint fbo,packBuffer,alignment,rowLength,skipRows,skipPixels,readBuffer;
    glGetIntegerv(0x8CAA,&fbo); glGetIntegerv(0x88ED,&packBuffer);
    glGetIntegerv(GL_PACK_ALIGNMENT,&alignment); glGetIntegerv(GL_PACK_ROW_LENGTH,&rowLength);
    glGetIntegerv(GL_PACK_SKIP_ROWS,&skipRows); glGetIntegerv(GL_PACK_SKIP_PIXELS,&skipPixels);
    bindFbo(0x8CA8,0); bindBuffer(0x88EB,0);
    glGetIntegerv(GL_READ_BUFFER,&readBuffer); glReadBuffer(GL_BACK);
    glPixelStorei(GL_PACK_ALIGNMENT,1); glPixelStorei(GL_PACK_ROW_LENGTH,0);
    glPixelStorei(GL_PACK_SKIP_ROWS,0); glPixelStorei(GL_PACK_SKIP_PIXELS,0);
    glReadPixels(0,0,w,h,GL_RGB,GL_UNSIGNED_BYTE,rgb.data());
    glPixelStorei(GL_PACK_ALIGNMENT,alignment); glPixelStorei(GL_PACK_ROW_LENGTH,rowLength);
    glPixelStorei(GL_PACK_SKIP_ROWS,skipRows); glPixelStorei(GL_PACK_SKIP_PIXELS,skipPixels);
    glReadBuffer(readBuffer); bindBuffer(0x88EB,packBuffer); bindFbo(0x8CA8,fbo);
    char path[MAX_PATH]; sprintf_s(path,"%s\\%05d-%s.ppm",destination,frame,stage);
    FILE *f=nullptr; if(fopen_s(&f,path,"wb")!=0) return;
    fprintf(f,"P6\n%u %u\n255\n",w,h);
    for(uint32_t y=h;y>0;--y) fwrite(rgb.data()+(y-1)*w*3,1,w*3,f);
    fclose(f);
}
static void begin(api::effect_runtime *rt,api::command_list*,api::resource_view,api::resource_view) {
    capture=destination[0] && frame>=40 && unsigned(frame)%stride<burst;
    if(capture) save(rt,"raw");
}
static void finish(api::effect_runtime *rt,api::command_list*,api::resource_view,api::resource_view) {
    if (!capture) return;
    save(rt,"lit");
    const char *dh="dh_uber_rt.fx";
    auto getBool=[&](const char *name) {
        bool b=false; auto u=rt->find_uniform_variable(dh,name);
        if(u.handle) rt->get_uniform_value_bool(u,&b,1);
        return b;
    };
    auto input=rt->find_technique(dh,"OAInput");
    auto weight=rt->find_uniform_variable(dh,"StableCameraWeight");
    float w=0;
    if(weight.handle) rt->get_uniform_value_float(weight,&w,1);
    char path[MAX_PATH]; sprintf_s(path,"%s\\states.csv",destination);
    FILE *f=nullptr;
    if(fopen_s(&f,path,"a")==0) {
        fprintf(f,"%d,%d,%d,%d,%g",frame,input.handle && rt->get_technique_state(input),
                getBool("bSSR"),getBool("bStillCameraDenoise"),w);
        for(const auto name:{"Eye","Forward","Right","Up","Projection"}) {
            float v[4]{}; auto u=rt->find_uniform_variable("ArenaLighting.fx",name);
            if(u.handle) rt->get_uniform_value_float(u,v,4);
            for(float x:v) fprintf(f,",%.9g",x);
        }
        fprintf(f,"\n"); fclose(f);
    }
}
static void present(api::effect_runtime *rt) {
    if(capture && GetEnvironmentVariableA("F3_COMPARE_PRESENT",nullptr,0)) save(rt,"present");
    capture=false;
    ++frame;
}
extern "C" __declspec(dllexport) const char *NAME="F3 fixed-view capture";
BOOL APIENTRY DllMain(HMODULE h,DWORD reason,LPVOID){
    if(reason==DLL_PROCESS_ATTACH){
        if(!reshade::register_addon(h)) return FALSE;
        using ev=reshade::addon_event;
        reshade::register_event<ev::init_effect_runtime>(start);
        reshade::register_event<ev::reshade_begin_effects>(begin);
        reshade::register_event<ev::reshade_finish_effects>(finish);
        reshade::register_event<ev::reshade_present>(present);
    }else if(reason==DLL_PROCESS_DETACH) reshade::unregister_addon(h);
    return TRUE;
}
