// Diagnostic-only ReShade probe. The normal game never loads this add-on.
// Read both full atlases, but save only observed red cells and their first
// post-removal values. Do not use readback runs for timing comparisons.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <GL/gl.h>
#include <reshade.hpp>
#include <chrono>
#include <cstdio>
#include <vector>
namespace api=reshade::api;
using Clock=std::chrono::steady_clock;
using BindBuffer=void (APIENTRY *)(GLenum,GLuint);
static BindBuffer bindBuffer;
static api::effect_runtime *host=nullptr;
static FILE *summary=nullptr,*cells=nullptr;
static Clock::time_point start;
static unsigned frame=0,steady=0,remaining=0;
static bool tested=false;
static constexpr const char *shader="ArenaLighting.fx";
static constexpr unsigned count=512*256;
static std::vector<float> grid(count*4),surface(count*4);
static std::vector<unsigned char> prior(count);

static void init(api::effect_runtime *rt) {
    if(host || rt->get_device()->get_api()!=api::device_api::opengl) return;
    bindBuffer=reinterpret_cast<BindBuffer>(wglGetProcAddress("glBindBuffer"));
    char folder[MAX_PATH],path[MAX_PATH];
    const DWORD len=GetEnvironmentVariableA("F3_CONFIDENCE",folder,MAX_PATH);
    if(!bindBuffer || !len || len>=MAX_PATH-24) return;
    sprintf_s(path,"%s\\confidence.csv",folder);
    if(fopen_s(&summary,path,"w")!=0) return;
    sprintf_s(path,"%s\\cells.csv",folder);
    if(fopen_s(&cells,path,"w")!=0) {fclose(summary);summary=nullptr;return;}
    fputs("frame,time,pulse,red,refreshed,ttl,history\n",summary);
    fputs("frame,slot,red,ttl,confidence,offset,nx,ny\n",cells);
    prior.assign(count,0);
    host=rt;frame=steady=remaining=0;tested=false;start=Clock::now();
}
static void destroy(api::effect_runtime *rt) {
    if(rt!=host) return;
    fclose(summary);fclose(cells);
    host=nullptr;summary=cells=nullptr;
}
static bool sample(const char* name,std::vector<float>& data) {
    auto var=host->find_texture_variable(shader,name);
    if(!var.handle) return false;
    api::resource_view view{};
    host->get_texture_binding(var,&view,nullptr);
    if(!view.handle) return false;
    const auto resource=host->get_device()->get_resource_from_view(view);
    if((resource.handle>>40)!=GL_TEXTURE_2D) return false;
    glBindTexture(GL_TEXTURE_2D,GLuint(resource.handle));
    GLint w=0,h=0;
    glGetTexLevelParameteriv(GL_TEXTURE_2D,0,GL_TEXTURE_WIDTH,&w);
    glGetTexLevelParameteriv(GL_TEXTURE_2D,0,GL_TEXTURE_HEIGHT,&h);
    if(w!=512 || h!=256) return false;
    glGetTexImage(GL_TEXTURE_2D,0,GL_RGBA,GL_FLOAT,data.data());
    return true;
}
static bool readUniform(const char *name,float *v,size_t n=4){
    auto h=host->find_uniform_variable(shader,name);
    if(!h.handle) return false;
    host->get_uniform_value_float(h,v,n);
    return true;
}
static void begin(api::effect_runtime *rt,api::command_list*,api::resource_view,api::resource_view) {
    if(rt!=host) return;
    auto h=rt->find_uniform_variable(shader,"QAFree");
    if(h.handle) rt->set_uniform_value_float(h,remaining?1.f:0.f);
}
static void finish(api::effect_runtime *rt,api::command_list*,api::resource_view,api::resource_view) {
    if(rt!=host) return;
    const double t=std::chrono::duration<double>(Clock::now()-start).count();
    float timing[4]{},forward[4]{},state[4]{},pulse=0;
    if(!readUniform("State",state) || !state[0] || !readUniform("Forward",forward)
            || !readUniform("CacheTime",timing) || !readUniform("QAFree",&pulse,1)) return;
    GLint pack=0,texture=0;
    glGetIntegerv(0x88ED,&pack);glGetIntegerv(GL_TEXTURE_BINDING_2D,&texture);
    glPushClientAttrib(GL_CLIENT_PIXEL_STORE_BIT);
    bindBuffer(0x88EB,0);
    glPixelStorei(GL_PACK_ALIGNMENT,1);glPixelStorei(GL_PACK_ROW_LENGTH,0);
    glPixelStorei(GL_PACK_SKIP_ROWS,0);glPixelStorei(GL_PACK_SKIP_PIXELS,0);
    glPixelStorei(GL_PACK_SWAP_BYTES,GL_FALSE);
    const bool ok=sample("GridNow",grid) && sample("SurfaceNow",surface);
    glBindTexture(GL_TEXTURE_2D,texture);glPopClientAttrib();bindBuffer(0x88EB,pack);
    if(!ok) return;
    unsigned alive=0,fresh=0;
    for(unsigned j=0;j<count;j++){
        const unsigned i=j*4;
        const bool red=grid[i]>.2f && grid[i+1]<.08f && grid[i+2]<.08f && grid[i+3]>0;
        if(red) {++alive;if(grid[i+3]>=timing[1]-.0001f) ++fresh;}
        if(red || prior[j])
            fprintf(cells,"%u,%u,%d,%.9g,%.9g,%.9g,%.9g,%.9g\n",frame,j,int(red),
                grid[i+3],surface[i+3],surface[i+2],surface[i],surface[i+1]);
        prior[j]=red;
    }
    fprintf(summary,"%u,%.9f,%d,%u,%u,%.9g,%d\n",frame,t,int(pulse>.5f),alive,fresh,timing[1],int(state[1]));
    if(remaining) --remaining;
    steady=forward[2]>.998f && fresh ? steady+1:0;
    if(!tested && steady>=40){tested=true;remaining=4;}
}
static void present(api::effect_runtime *rt){if(rt==host) ++frame;}
extern "C" __declspec(dllexport) const char *NAME="F3 surface confidence QA";
BOOL APIENTRY DllMain(HMODULE h,DWORD reason,LPVOID){
    if(reason==DLL_PROCESS_ATTACH){
        if(!reshade::register_addon(h))return FALSE;
        using ev=reshade::addon_event;
        reshade::register_event<ev::init_effect_runtime>(init);
        reshade::register_event<ev::destroy_effect_runtime>(destroy);
        reshade::register_event<ev::reshade_begin_effects>(begin);
        reshade::register_event<ev::reshade_finish_effects>(finish);
        reshade::register_event<ev::reshade_present>(present);
    }else if(reason==DLL_PROCESS_DETACH)reshade::unregister_addon(h);
    return TRUE;
}
