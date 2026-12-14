#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <GL/gl.h>
#include <reshade.hpp>
#include <cstdio>

namespace api = reshade::api;
static api::effect_runtime *active = nullptr;
static FILE *matrices = nullptr;
static int frame = 0, calls = 0, clears = 0;
static bool effects = false;

static FILE *openLog(const char *name) {
    char path[MAX_PATH];
    auto size = GetEnvironmentVariableA(name, path, MAX_PATH);
    FILE *file = nullptr;
    if (size && size < MAX_PATH) fopen_s(&file, path, "w");
    return file;
}

static void init(api::effect_runtime *rt) {
    if (rt->get_device()->get_api() != api::device_api::opengl) return;
    active = rt;
    matrices = openLog("F3_MATRIX_LOG");
    frame = calls = clears = 0;
    effects = false;
}
static void destroy(api::effect_runtime *rt) {
    if (rt != active) return;
    if (matrices) fclose(matrices);
    active = nullptr;
    matrices = nullptr;
}
static bool clearDepth(api::command_list *, api::resource_view, const float *depth,
                       const uint8_t *, uint32_t, const api::rect *) {
    if (active && !effects && depth) ++clears;
    return false;
}
static bool observe(api::command_list *cmd, unsigned count) {
    if (!active || effects || cmd->get_device() != active->get_device()) return false;
    ++calls;
    if (!matrices || frame%75) return false;
    GLfloat p[16], m[16], range[2];
    GLint vp[4];
    glGetFloatv(GL_PROJECTION_MATRIX, p);
    glGetFloatv(GL_MODELVIEW_MATRIX, m);
    glGetFloatv(GL_DEPTH_RANGE, range);
    glGetIntegerv(GL_VIEWPORT, vp);
    fprintf(matrices, "%d,%d,%d,%u,%d,%d,%g,%g", frame,calls,clears,count,vp[2],vp[3],range[0],range[1]);
    for (float v:p) fprintf(matrices,",%.9g",v);
    for (float v:m) fprintf(matrices,",%.9g",v);
    fprintf(matrices,"\n");
    return false;
}
static bool draw(api::command_list *c,uint32_t n,uint32_t,uint32_t,uint32_t) { return observe(c,n); }
static bool indexed(api::command_list *c,uint32_t n,uint32_t,uint32_t,int32_t,uint32_t) { return observe(c,n); }
static void begin(api::effect_runtime *rt,api::command_list *,api::resource_view,api::resource_view) {
    if (rt != active) return;
    effects = true;
    if (matrices && frame%75 == 0) fflush(matrices);
}
static void present(api::effect_runtime *rt) {
    if (rt != active) return;
    effects = false;
    calls = clears = 0;
    ++frame;
}
extern "C" __declspec(dllexport) const char *NAME="POSTAL 2 F3 Matrix Probe";
BOOL APIENTRY DllMain(HMODULE h,DWORD reason,LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        if (!reshade::register_addon(h)) return FALSE;
        using ev=reshade::addon_event;
        reshade::register_event<ev::init_effect_runtime>(init);
        reshade::register_event<ev::destroy_effect_runtime>(destroy);
        reshade::register_event<ev::draw>(draw);
        reshade::register_event<ev::draw_indexed>(indexed);
        reshade::register_event<ev::clear_depth_stencil_view>(clearDepth);
        reshade::register_event<ev::reshade_begin_effects>(begin);
        reshade::register_event<ev::reshade_present>(present);
    } else if (reason == DLL_PROCESS_DETACH) reshade::unregister_addon(h);
    return TRUE;
}
