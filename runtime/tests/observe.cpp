// Independent CPU-side observations for verifying the camera adapter's CSV.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <reshade.hpp>
#include <array>
#include <cstdio>

namespace api = reshade::api;
static api::effect_runtime *active = nullptr;
static FILE *logFile = nullptr;
static unsigned frame = 0;

static void init(api::effect_runtime *rt) {
    if (active || rt->get_device()->get_api() != api::device_api::opengl) return;
    char path[MAX_PATH];
    const auto length = GetEnvironmentVariableA("F3_OBSERVE",path,MAX_PATH);
    if (!length || length >= MAX_PATH || fopen_s(&logFile,path,"w") != 0) return;
    active = rt;
    frame = 0;
    fprintf(logFile,"frame,enabled,f3,dh,dh_denoise,valid,history,seq,screen_only,view,reflection\n");
}

static void destroy(api::effect_runtime *rt) {
    if (active != rt) return;
    fclose(logFile);
    logFile = nullptr;
    active = nullptr;
}

static bool enabled(const char *effect, const char *name) {
    const auto technique = active->find_technique(effect,name);
    return technique.handle && active->get_technique_state(technique);
}

static std::array<float,4> readUniform(const char *name, size_t count) {
    std::array<float,4> values{};
    const auto variable = active->find_uniform_variable("ArenaLighting.fx",name);
    if (variable.handle) active->get_uniform_value_float(variable,values.data(),count);
    return values;
}

static void finish(api::effect_runtime *rt, api::command_list *, api::resource_view, api::resource_view) {
    if (rt != active) return;
    const auto state = readUniform("State",4);
    const auto modes = readUniform("Modes",4);
    const auto reflection = readUniform("ReflectionAmount",1);
    fprintf(logFile,"%u,%d,%d,%d,%d,%d,%d,%d,%d,%d,%.8g\n",
        frame, rt->get_effects_state(), enabled("ArenaLighting.fx","ArenaLighting"),
        enabled("dh_uber_rt.fx","DH_UBER_RT"), enabled("dh_uber_rt.fx","OAStaticDenoise"),
        int(state[0]), int(state[1]), int(state[3]), int(modes[0]), int(modes[1]), reflection[0]);
    if (frame % 64 == 0) fflush(logFile);
}

static void present(api::effect_runtime *rt) {
    if (rt == active) ++frame;
}

extern "C" __declspec(dllexport) const char *NAME = "F3 frame observer";
BOOL APIENTRY DllMain(HMODULE h, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        if (!reshade::register_addon(h)) return FALSE;
        using ev = reshade::addon_event;
        reshade::register_event<ev::init_effect_runtime>(init);
        reshade::register_event<ev::destroy_effect_runtime>(destroy);
        reshade::register_event<ev::reshade_finish_effects>(finish);
        reshade::register_event<ev::reshade_present>(present);
    } else if (reason == DLL_PROCESS_DETACH) {
        reshade::unregister_addon(h);
    }
    return TRUE;
}
