// Optional test-only diagnostics. Never loaded into either interactive player.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <GL/gl.h>
#include <reshade.hpp>
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdint>
#include <vector>
namespace api = reshade::api;
using Clock=std::chrono::steady_clock;
using Names=void (APIENTRY *)(GLsizei,GLuint*);
using Counter=void (APIENTRY *)(GLuint,GLenum);
using Result=void (APIENTRY *)(GLuint,GLenum,uint64_t*);
using BindBuffer=void (APIENTRY *)(GLenum,GLuint);
static api::effect_runtime *host=nullptr;
static Names generate,drop;
static Counter counter;
static Result result;
static BindBuffer bindBuffer;
static FILE *gpu,*grid;
static unsigned frame;
static Clock::time_point start;
struct Sample {
    GLuint q[5];
    unsigned number, parts;
    bool ready;
};
constexpr unsigned slots=32;
static Sample samples[slots];
static Sample *active=nullptr;
static FILE *stream(const char *var,const char *header){
    char path[MAX_PATH];
    DWORD n=GetEnvironmentVariableA(var,path,MAX_PATH);
    FILE *f=nullptr;
    if(n && n<MAX_PATH && fopen_s(&f,path,"w")==0) fputs(header,f);
    return f;
}
static void init(api::effect_runtime *rt){
    if(host || rt->get_device()->get_api()!=api::device_api::opengl) return;
    generate=reinterpret_cast<Names>(wglGetProcAddress("glGenQueries"));
    drop=reinterpret_cast<Names>(wglGetProcAddress("glDeleteQueries"));
    counter=reinterpret_cast<Counter>(wglGetProcAddress("glQueryCounter"));
    result=reinterpret_cast<Result>(wglGetProcAddress("glGetQueryObjectui64v"));
    bindBuffer=reinterpret_cast<BindBuffer>(wglGetProcAddress("glBindBuffer"));
    grid=bindBuffer?stream("F3_GRID_LOG","frame,time,red_cells,max_remaining\n"):nullptr;
    gpu=!grid && generate && drop && counter && result?
        stream("F3_GPU_LOG","frame,gpu_ms,prepare_ms,grid_ms,trace_ms,resolve_ms\n"):nullptr;
    if(!gpu && !grid) return;
    host=rt;frame=0;start=Clock::now();
    if(gpu) for(auto &s:samples){s={};generate(5,s.q);}
}
static void collect(Sample &s){
    if(!s.ready) return;
    s.ready=false;
    uint64_t t[5]={}, available=0;
    result(s.q[4],0x8867,&available); // GL_QUERY_RESULT_AVAILABLE, never wait for GPU
    if(!available) return;
    for(unsigned i=0;i<5;i++)
        if(!i || i==4 || s.parts==3) result(s.q[i],0x8866,&t[i]);
    if(t[4]<t[0]) return;
    fprintf(gpu,"%u,%.6f",s.number,double(t[4]-t[0])/1e6);
    for(unsigned i=0;i<4;i++)
        fprintf(gpu,",%.6f",s.parts==3 && t[i+1]>=t[i]?double(t[i+1]-t[i])/1e6:-1.);
    fputc('\n',gpu);
}
static void destroy(api::effect_runtime *rt){
    if(host!=rt) return;
    if(gpu){
        for(unsigned i=0;i<slots;i++){
            auto &s=samples[(frame+i)%slots];
            collect(s);drop(5,s.q);
        }
        fclose(gpu);
    }
    if(grid) fclose(grid);
    host=nullptr;active=nullptr;gpu=grid=nullptr;
}
static void begin(api::effect_runtime *rt,api::command_list*,api::resource_view,api::resource_view){
    if(rt!=host || !gpu) return;
    active=&samples[frame%slots];
    collect(*active); active->number=frame;active->parts=0;
    counter(active->q[0],0x8E28); // GL_TIMESTAMP
}
static void rendered(api::effect_runtime *rt,api::effect_technique tech,api::command_list*,api::resource_view,api::resource_view){
    if(rt!=host || !active || active->parts>=3) return;
    const char *names[]={"F3Prepare","F3Grid","F3Trace"};
    if(tech.handle==rt->find_technique("ArenaLighting.fx",names[active->parts]).handle)
        counter(active->q[++active->parts],0x8E28);
}
// The calibration map's only red object is its ceiling panel. This readback
// is deliberately mutually exclusive with timing measurements.
static void inspectGrid(api::effect_runtime *rt){
    double elapsed=std::chrono::duration<double>(Clock::now()-start).count();
    auto var=rt->find_texture_variable("ArenaLighting.fx","GridNow");
    if(!var.handle) return;
    api::resource_view view{};
    rt->get_texture_binding(var,&view,nullptr);
    if(!view.handle) return;
    auto res=rt->get_device()->get_resource_from_view(view);
    if((res.handle>>40)!=GL_TEXTURE_2D) return;
    GLint pack,texture,width,height;
    glGetIntegerv(0x88ED,&pack); glGetIntegerv(GL_TEXTURE_BINDING_2D,&texture);
    glPushClientAttrib(GL_CLIENT_PIXEL_STORE_BIT);
    bindBuffer(0x88EB,0);
    glPixelStorei(GL_PACK_ALIGNMENT,1); glPixelStorei(GL_PACK_ROW_LENGTH,0);
    glPixelStorei(GL_PACK_SKIP_ROWS,0); glPixelStorei(GL_PACK_SKIP_PIXELS,0);
    glPixelStorei(GL_PACK_SWAP_BYTES,GL_FALSE);
    glBindTexture(GL_TEXTURE_2D,GLuint(res.handle));
    glGetTexLevelParameteriv(GL_TEXTURE_2D,0,GL_TEXTURE_WIDTH,&width);
    glGetTexLevelParameteriv(GL_TEXTURE_2D,0,GL_TEXTURE_HEIGHT,&height);
    if(width==512 && height==256){
        static std::vector<float> voxels(512*256*4);
        glGetTexImage(GL_TEXTURE_2D,0,GL_RGBA,GL_FLOAT,voxels.data());
        unsigned count=0;
        float remaining=0;
        for(size_t i=0;i<voxels.size();i+=4)
            if(voxels[i]>.20f && voxels[i+1]<.08f && voxels[i+2]<.08f && voxels[i+3]>0){
                count++;remaining=std::max(remaining,voxels[i+3]);
            }
        fprintf(grid,"%u,%.9f,%u,%.9f\n",frame,elapsed,count,remaining);
    }
    glBindTexture(GL_TEXTURE_2D,texture); glPopClientAttrib();bindBuffer(0x88EB,pack);
}
static void finish(api::effect_runtime *rt,api::command_list*,api::resource_view,api::resource_view){
    if(rt!=host) return;
    if(active){ counter(active->q[4],0x8E28);active->ready=true;active=nullptr; }
    if(grid) inspectGrid(rt);
}
static void present(api::effect_runtime *rt){ if(rt==host) ++frame; }
extern "C" __declspec(dllexport) const char *NAME="F3 GPU diagnostics";
BOOL APIENTRY DllMain(HMODULE h,DWORD reason,LPVOID){
    if(reason==DLL_PROCESS_ATTACH){
        if(!reshade::register_addon(h)) return FALSE;
        using ev=reshade::addon_event;
        reshade::register_event<ev::init_effect_runtime>(init);
        reshade::register_event<ev::destroy_effect_runtime>(destroy);
        reshade::register_event<ev::reshade_begin_effects>(begin);
        reshade::register_event<ev::reshade_render_technique>(rendered);
        reshade::register_event<ev::reshade_finish_effects>(finish);
        reshade::register_event<ev::reshade_present>(present);
    } else if(reason==DLL_PROCESS_DETACH) reshade::unregister_addon(h);
    return TRUE;
}
