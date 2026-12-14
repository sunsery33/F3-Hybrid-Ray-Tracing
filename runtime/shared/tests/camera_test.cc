// Compile as C++17. This test needs neither OpenGL nor a ReShade runtime.
#include "../camera.hpp"
#include <cassert>
#include <cstdio>

using namespace f3;
using namespace std::chrono_literals;

static void checkConventions() {
    // Same eye and basis, represented with opposite camera Z and projection Z.
    float m[16] = {1,0,0,0, 0,1,0,0, 0,0,1,0, -3,8,-5,1};
    float p[16] = {1,0,0,0, 0,2,0,0, 0,0,1.01f,1, 0,0,-2,0};
    Pose a, b;
    assert(decodePose(p, m, 1, a));
    assert((a.eye == Vec4{3,-8,5,0}));
    m[10] *= -1;
    m[14] *= -1;
    p[10] *= -1;
    p[11] *= -1;
    assert(decodePose(p, m, -1, b));
    assert(sameView(a, b) && a.right == b.right && a.proj == b.proj);
    m[0] = 1.2f;
    assert(!decodePose(p, m, -1, b));
}

static void checkVotes() {
    CameraVotes votes;
    Pose a, b, winner;
    b.eye[0] = 1;
    votes.submit(a);
    votes.submit(b);
    assert(votes.select(winner) == 1 && sameView(winner, a));
    votes.submit(b);
    assert(votes.select(winner) == 2 && sameView(winner, b));
    assert(votes.draws() == 3);
    votes.clear();
    assert(votes.draws() == 0 && votes.select(winner) == 0);
}

static void checkHistory() {
    History h;
    Pose p;
    auto tick = Clock::time_point{};
    auto step = [&](bool applied, bool switchNext, bool valid, double dt) {
        tick += std::chrono::duration_cast<Clock::duration>(std::chrono::duration<double>(dt));
        h.update(p, applied, tick);
        assert(h.valid == valid);
        assert(std::abs(h.seconds - (valid ? dt : 0.0)) < 1.e-6);
        h.previous = p;
        h.advance(applied, switchNext);
    };
    step(true, false, false, .01);   // startup
    step(true, false, true, .008);
    step(true, true, true, .021);    // F7 applies after logging
    step(true, false, false, .010);
    step(true, false, true, 2.75);   // stalled frame must expire old voxels
    step(false, false, false, .012);
    step(true, false, false, .007);
    p.eye[1] = 161;
    step(true, false, false, .010); // teleport
    step(true, false, true, .010);
    for (int fps : {30,60,125,200,300}) {
        // Quantize each time point once, avoiding a rounded per-frame step.
        History t;
        double elapsed = 0;
        for (int n = 0; n <= fps * 6 / 5; ++n) {
            const auto time = Clock::time_point{} +
                std::chrono::duration_cast<Clock::duration>(std::chrono::duration<double>(double(n)/fps));
            t.update(p, true, time);
            elapsed += t.seconds;
            t.previous = p;
            t.advance(true, false);
        }
        assert(std::abs(elapsed - cacheLifetimeSeconds) < 1.e-6);
    }
}

int main() {
    checkConventions();
    checkVotes();
    checkHistory();
    puts("Camera conventions, vote selection, history validity and elapsed-time checks passed.");
}
