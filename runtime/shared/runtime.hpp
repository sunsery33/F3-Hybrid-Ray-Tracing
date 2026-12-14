#pragma once

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <GL/gl.h>
#include <reshade.hpp>
#include <cstdio>
#include "camera.hpp"

namespace f3 {
namespace api = reshade::api;
constexpr const char *effect = "ArenaLighting.fx";

inline FILE *openLog(const char *variable, const char *header) {
    char path[MAX_PATH];
    const DWORD length = GetEnvironmentVariableA(variable, path, MAX_PATH);
    FILE *file = nullptr;
    if (length && length < MAX_PATH && fopen_s(&file, path, "w") == 0)
        fputs(header, file);
    return file;
}

inline void uniform(api::effect_runtime *rt, const char *name, const Vec4 &value) {
    const auto h = rt->find_uniform_variable(effect, name);
    if (h.handle) rt->set_uniform_value_float(h, value.data(), 4);
}

// Optional hooks for engine-specific behavior. Each game compiles a separate
// add-on with a single adapter and a single OpenGL effect runtime.
struct Hooks {
    static constexpr bool monitorDepthClears = false;
    void init() {}
    void reload() {}
    void setupDepth(api::effect_runtime *) {}
    void destroyDepth(api::effect_runtime *) {}
    void captureDepth(GLint, uint32_t, uint32_t) {}
    bool hasDepth() const { return true; }
    void logDepth(api::effect_runtime *, int) {}
    bool worldPhase() const { return true; }
    void onDepthClear() {}
    void begin(api::effect_runtime *, const Pose &, const Pose &, bool) {}
    void finish(api::effect_runtime *, const Pose &, int, bool, Clock::time_point) {}
    void advance(bool) {}
};

template<class Adapter>
class Runtime {
    inline static Adapter game{};
    inline static api::effect_runtime *runtime = nullptr;
    inline static api::resource preHud{};
    inline static CameraVotes votes{};
    inline static History history{};
    inline static Pose current{};
    inline static int frame = 0, viewMode = 0, screenOnly = 0;
    inline static bool copied = false, insideEffects = false, applied = false;
    inline static Clock::time_point lastPresent{};
    inline static FILE *metrics = nullptr, *timeLog = nullptr;

    static void init(api::effect_runtime *rt) {
        if (runtime || rt->get_device()->get_api() != api::device_api::opengl) return;
        runtime = rt;
        game = {};
        game.init();
        votes.clear();
        history = {};
        current = {};
        preHud = {};
        frame = viewMode = 0;
        copied = insideEffects = applied = false;
        char screen[2]{};
        screenOnly = GetEnvironmentVariableA("F3_SCREEN", screen, sizeof(screen)) == 1 && screen[0] == '1';
        lastPresent = Clock::now();
        metrics = openLog("OA_RT_METRICS",
            "frame,ms,perspective_draws,world_draws,eye_x,eye_y,eye_z,forward_x,forward_y,forward_z,pre_hud,applied,screen_only,view\n");
        timeLog = openLog("F3_TIME_LOG", "frame,delta_seconds,lifetime_seconds,history\n");
    }

    static void destroy(api::effect_runtime *rt) {
        if (rt != runtime) return;
        game.destroyDepth(rt);
        if (metrics) fclose(metrics);
        if (timeLog) fclose(timeLog);
        metrics = timeLog = nullptr;
        runtime = nullptr;
        preHud = {};
    }

    static void reload(api::effect_runtime *rt) {
        if (rt != runtime) return;
        game.reload();
        game.setupDepth(rt);
        history = {};
        applied = false;
        preHud = {};
        const auto variable = rt->find_texture_variable(effect, "PreHud");
        if (!variable.handle) return;
        api::resource_view view{};
        rt->get_texture_binding(variable, &view, nullptr);
        if (view.handle) preHud = rt->get_device()->get_resource_from_view(view);
    }

    static void copyWorldColor() {
        if (copied || !preHud.handle || !votes.draws() || !runtime->get_effects_state()) return;
        // Read the active draw buffer before the HUD. The swapchain image can
        // still contain the previous present at this point.
        using BindFramebuffer = void (APIENTRY *)(GLenum, GLuint);
        static const auto bindFramebuffer = reinterpret_cast<BindFramebuffer>(wglGetProcAddress("glBindFramebuffer"));
        if (!bindFramebuffer || (preHud.handle >> 40) != GL_TEXTURE_2D) return;
        constexpr GLenum readFramebuffer = 0x8CA8, readBinding = 0x8CAA, drawBinding = 0x8CA6;
        GLint readFbo = 0, drawFbo = 0, drawBuffer = 0, readBuffer = 0, texture = 0;
        glGetIntegerv(drawBinding, &drawFbo);
        glGetIntegerv(GL_DRAW_BUFFER, &drawBuffer);
        if (drawBuffer == GL_NONE) return;
        glGetIntegerv(readBinding, &readFbo);
        bindFramebuffer(readFramebuffer, drawFbo);
        glGetIntegerv(GL_READ_BUFFER, &readBuffer);
        glReadBuffer(drawBuffer == GL_FRONT_AND_BACK ? GL_BACK : drawBuffer);
        glGetIntegerv(GL_TEXTURE_BINDING_2D, &texture);
        glBindTexture(GL_TEXTURE_2D, static_cast<GLuint>(preHud.handle));
        uint32_t width = 0, height = 0;
        runtime->get_screenshot_width_and_height(&width, &height);
        glCopyTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, 0, 0, width, height);
        // Same read framebuffer and dimensions, before restoring GL bindings.
        game.captureDepth(drawFbo, width, height);
        glBindTexture(GL_TEXTURE_2D, texture);
        glReadBuffer(readBuffer);
        bindFramebuffer(readFramebuffer, readFbo);
        copied = true;
    }

    static bool onClear(api::command_list *cmd, api::resource_view, const float *depth,
                        const uint8_t *, uint32_t, const api::rect *) {
        if (runtime && !insideEffects && depth && cmd->get_device() == runtime->get_device()) {
            copyWorldColor();
            game.onDepthClear();
        }
        return false;
    }

    static bool observe(api::command_list *cmd) {
        if (!runtime || copied || insideEffects || !game.worldPhase() ||
            cmd->get_device() != runtime->get_device()) return false;
        GLfloat p[16], m[16], range[2];
        glGetFloatv(GL_PROJECTION_MATRIX, p);
        if (std::abs(p[11] - Adapter::viewZ) > .001f || p[0] <= 0.f || p[5] <= 0.f) {
            if (std::abs(p[11]) < .001f) copyWorldColor();
            return false;
        }
        glGetFloatv(GL_DEPTH_RANGE, range);
        if (range[1] < .95f) { copyWorldColor(); return false; }
        glGetFloatv(GL_MODELVIEW_MATRIX, m);
        Pose pose;
        if (decodePose(p, m, Adapter::viewZ, pose)) votes.submit(pose);
        return false;
    }
    static bool draw(api::command_list *cmd, uint32_t, uint32_t, uint32_t, uint32_t) {
        return observe(cmd);
    }
    static bool indexed(api::command_list *cmd, uint32_t, uint32_t, uint32_t, int32_t, uint32_t) {
        return observe(cmd);
    }

    static void begin(api::effect_runtime *rt, api::command_list *, api::resource_view, api::resource_view) {
        if (rt != runtime) return;
        insideEffects = true;
        const bool valid = votes.select(current) > 0 && game.hasDepth();
        game.begin(rt, current, history.previous, valid);
        const auto lighting = rt->find_technique(effect, "ArenaLighting");
        applied = valid && rt->get_effects_state() && lighting.handle &&
            rt->get_technique_state(lighting) && rt->find_uniform_variable(effect, "State").handle;
        history.update(current, applied, Clock::now());
        uniform(rt, "CacheTime", {history.seconds, cacheLifetimeSeconds, 0, 0});
        if (!valid) {
            uniform(rt, "State", {0, 0, 0, 0});
            return;
        }
        const Pose &old = history.valid ? history.previous : current;
        uniform(rt, "Eye", current.eye);
        uniform(rt, "Right", current.right);
        uniform(rt, "Up", current.up);
        uniform(rt, "Forward", current.forward);
        uniform(rt, "Projection", current.proj);
        uniform(rt, "PriorEye", old.eye);
        uniform(rt, "PriorRight", old.right);
        uniform(rt, "PriorUp", old.up);
        uniform(rt, "PriorForward", old.forward);
        uniform(rt, "PriorProj", old.proj);
        uniform(rt, "State", {1.f, float(history.valid), float(copied), float(frame%4096)});
        uniform(rt, "Modes", {float(screenOnly), float(viewMode), 0, 0});
        history.previous = current;
    }
    static void finish(api::effect_runtime *rt, api::command_list *, api::resource_view, api::resource_view) {
        if (rt != runtime) return;
        insideEffects = false;
        game.finish(rt, current, frame, applied, history.lastSample);
    }

    static void presented(api::effect_runtime *rt) {
        if (rt != runtime) return;
        const auto now = Clock::now();
        if (metrics) {
            const auto ms = std::chrono::duration<double, std::milli>(now - lastPresent).count();
            Pose selected;
            const int count = votes.select(selected);
            fprintf(metrics, "%d,%.3f,%d,%d,%.3f,%.3f,%.3f,%.4f,%.4f,%.4f,%d,%d,%d,%d\n",
                frame, ms, votes.draws(), count, selected.eye[0], selected.eye[1], selected.eye[2],
                selected.forward[0], selected.forward[1], selected.forward[2], copied, applied, screenOnly, viewMode);
            if (frame%64 == 0) fflush(metrics);
        }
        if (timeLog) {
            fprintf(timeLog, "%d,%.9f,%.6f,%d\n", frame, history.seconds, cacheLifetimeSeconds, history.valid);
            if (frame%64 == 0) fflush(timeLog);
        }
        game.logDepth(rt, frame);
        // Log this frame before consuming the shortcuts for the next one.
        const bool switched = rt->is_key_pressed(VK_F7);
        if (switched) screenOnly ^= 1;
        if (rt->is_key_pressed(VK_F8)) viewMode = (viewMode + 1) % 5;
        lastPresent = now;
        history.advance(applied, switched);
        game.advance(history.reusable);
        applied = copied = insideEffects = false;
        ++frame;
        votes.clear();
    }
public:
    static BOOL entry(HMODULE h, DWORD reason) {
        if (reason == DLL_PROCESS_ATTACH) {
            if (!reshade::register_addon(h)) return FALSE;
            using ev = reshade::addon_event;
            reshade::register_event<ev::init_effect_runtime>(init);
            reshade::register_event<ev::destroy_effect_runtime>(destroy);
            reshade::register_event<ev::reshade_reloaded_effects>(reload);
            if constexpr (Adapter::monitorDepthClears)
                reshade::register_event<ev::clear_depth_stencil_view>(onClear);
            reshade::register_event<ev::draw>(draw);
            reshade::register_event<ev::draw_indexed>(indexed);
            reshade::register_event<ev::reshade_begin_effects>(begin);
            reshade::register_event<ev::reshade_finish_effects>(finish);
            reshade::register_event<ev::reshade_present>(presented);
        } else if (reason == DLL_PROCESS_DETACH) reshade::unregister_addon(h);
        return TRUE;
    }
};
} // namespace f3
