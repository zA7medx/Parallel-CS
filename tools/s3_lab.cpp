// Stage 3 schedule laboratory: how the OpenMP loop schedule shares the force work between threads.
//
//   full  The project's force loop: every body i sums over all N bodies and writes only its own acceleration.
//         Every iteration costs the same, so a plain static schedule should already be balanced.
//   tri   The Newton's-third-law loop (race 2 of Assignment 2): each pair (i, j > i) is computed once and added to
//         both bodies, with private copies per thread (array reduction) so there is no race. Iteration i costs
//         N - 1 - i pairs, so the first iterations are the most expensive: a plain static schedule gives the first
//         thread far more work than the last (at 8 threads about 23% of the pairs instead of 12.5%).
//
// Schedules: static (one block per thread), static,1 (cyclic), dynamic,16, guided. For every run the program also
// records when each thread finished its share; the imbalance is the slowest thread's time over the mean time
// (1.00 = perfectly balanced). Results are checked against the sequential full loop (relative tolerance 1e-9).
//
// Build:  g++ -std=c++17 -O2 -fno-math-errno -fopenmp tools/s3_lab.cpp src/nbody.cpp -o build/s3-lab
// Run:    build/s3-lab --n 4000 --evals 3 --reps 7 --threads 1,2,4,8 --csv > s3_schedules.csv
#include <omp.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

#include "../src/nbody.hpp"

namespace {

using Acc = std::vector<double>;  // ax | ay | az, 3n values
struct Ctx { const nb::System* s; double G, eps2; long n; };

// steady_clock, not omp_get_wtime: with MinGW the OpenMP clock was too coarse for runs of a few milliseconds.
inline double now_s() { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); }

void full_seq(const Ctx& c, Acc& a) {
    const auto& s = *c.s; const long n = c.n;
    for (long i = 0; i < n; ++i) {
        double axi = 0, ayi = 0, azi = 0;
        for (long j = 0; j < n; ++j) {
            const double dx = s.x[j] - s.x[i], dy = s.y[j] - s.y[i], dz = s.z[j] - s.z[i];
            const double inv = 1.0 / std::sqrt(dx * dx + dy * dy + dz * dz + c.eps2);
            const double f = c.G * s.m[j] * inv * inv * inv;
            axi += f * dx; ayi += f * dy; azi += f * dz;
        }
        a[i] = axi; a[n + i] = ayi; a[2 * n + i] = azi;
    }
}

// done[t] = seconds from the start of the region until thread t finished its iterations.
void full_omp(const Ctx& c, Acc& a, std::vector<double>& done) {
    const auto& s = *c.s; const long n = c.n;
    const double t0 = now_s();
#pragma omp parallel
    {
#pragma omp for schedule(runtime) nowait
        for (long i = 0; i < n; ++i) {
            double axi = 0, ayi = 0, azi = 0;
            for (long j = 0; j < n; ++j) {
                const double dx = s.x[j] - s.x[i], dy = s.y[j] - s.y[i], dz = s.z[j] - s.z[i];
                const double inv = 1.0 / std::sqrt(dx * dx + dy * dy + dz * dz + c.eps2);
                const double f = c.G * s.m[j] * inv * inv * inv;
                axi += f * dx; ayi += f * dy; azi += f * dz;
            }
            a[i] = axi; a[n + i] = ayi; a[2 * n + i] = azi;
        }
        done[static_cast<std::size_t>(omp_get_thread_num())] = now_s() - t0;
    }
}

void tri_omp(const Ctx& c, Acc& a, std::vector<double>& done) {
    const auto& s = *c.s; const long n = c.n;
    std::fill(a.begin(), a.end(), 0.0);
    double* A = a.data();
    const long len = 3 * n;
    const double t0 = now_s();
#pragma omp parallel
    {
        // nowait: each thread records the moment its own share (and its part of the reduction) is finished;
        // the end of the parallel region still waits for everyone before A is used.
#pragma omp for schedule(runtime) reduction(+ : A[:len]) nowait
        for (long i = 0; i < n; ++i)
            for (long j = i + 1; j < n; ++j) {
                const double dx = s.x[j] - s.x[i], dy = s.y[j] - s.y[i], dz = s.z[j] - s.z[i];
                const double inv = 1.0 / std::sqrt(dx * dx + dy * dy + dz * dz + c.eps2);
                const double g3 = c.G * inv * inv * inv;
                const double fi = g3 * s.m[j], fj = g3 * s.m[i];
                A[i] += fi * dx; A[n + i] += fi * dy; A[2 * n + i] += fi * dz;
                A[j] -= fj * dx; A[n + j] -= fj * dy; A[2 * n + j] -= fj * dz;
            }
        done[static_cast<std::size_t>(omp_get_thread_num())] = now_s() - t0;
    }
}

double max_rel_diff(const Acc& a, const Acc& ref) {
    double num = 0, den = 0;
    for (std::size_t k = 0; k < a.size(); ++k) { num = std::max(num, std::fabs(a[k] - ref[k])); den = std::max(den, std::fabs(ref[k])); }
    return den > 0 ? num / den : num;
}

std::vector<int> parse_list(const char* s) {
    std::vector<int> out; std::string t(s); std::size_t p = 0;
    while (p < t.size()) { std::size_t q = t.find(',', p); if (q == std::string::npos) q = t.size(); out.push_back(std::atoi(t.substr(p, q - p).c_str())); p = q + 1; }
    return out;
}

struct Sched { const char* name; omp_sched_t kind; int chunk; };

}  // namespace

int main(int argc, char** argv) {
    long n = 4000; int reps = 7, evals = 3; std::uint64_t seed = 12345; bool csv = false;
    std::vector<int> threads = {1, 2, 4, 8};
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--csv") csv = true;
        else if (i + 1 < argc && a == "--n") n = std::atol(argv[++i]);
        else if (i + 1 < argc && a == "--reps") reps = std::atoi(argv[++i]);
        else if (i + 1 < argc && a == "--evals") evals = std::atoi(argv[++i]);
        else if (i + 1 < argc && a == "--seed") seed = std::strtoull(argv[++i], nullptr, 10);
        else if (i + 1 < argc && a == "--threads") threads = parse_list(argv[++i]);
        else { std::puts("usage: s3-lab [--n N] [--evals E] [--reps R] [--threads 1,2,4,8] [--seed K] [--csv]\n"
                         "  times E force evaluations per run, R runs per configuration, for the full and the triangular loop\n"
                         "  with the schedules static, static,1, dynamic,16 and guided"); return 2; }
    }
    if (n < 2 || reps < 1 || evals < 1) { std::puts("n >= 2, reps >= 1, evals >= 1 required"); return 2; }
    nb::System s; nb::init_random(s, static_cast<std::size_t>(n), seed);
    const Ctx c{&s, 1.0, 0.05 * 0.05, n};
    const double tol = 1e-9;
    using clk = std::chrono::steady_clock;

    Acc ref(3 * n), a(3 * n);
    // sequential reference and its time (the baseline for the speed-up of both loops)
    double seq_best = 1e300;
    if (csv) std::puts("loop,schedule,threads,n,evals,rep,seconds,imbalance,rel_error,correct");
    for (int r = 1; r <= reps; ++r) {
        const auto t0 = clk::now();
        for (int e = 0; e < evals; ++e) full_seq(c, ref);
        const double sec = std::chrono::duration<double>(clk::now() - t0).count();
        seq_best = std::min(seq_best, sec);
        if (csv) std::printf("seq,none,1,%ld,%d,%d,%.6f,1.000,0.000e+00,yes\n", n, evals, r, sec);
        else std::printf("seq        threads 1  run %d  %.4f s\n", r, sec);
    }

    const std::vector<Sched> scheds = {{"static", omp_sched_static, 0}, {"static1", omp_sched_static, 1},
                                       {"dynamic16", omp_sched_dynamic, 16}, {"guided", omp_sched_guided, 0}};
    int failures = 0;
    for (const char* loop : {"full", "tri"})
        for (const auto& sc : scheds)
            for (int t : threads) {
                omp_set_num_threads(t);
                omp_set_schedule(sc.kind, sc.chunk);
                std::vector<double> done(static_cast<std::size_t>(t), 0.0);
                for (int r = 1; r <= reps; ++r) {
                    double imb_sum = 0.0;
                    const auto t0 = clk::now();
                    for (int e = 0; e < evals; ++e) {
                        std::fill(done.begin(), done.end(), 0.0);
                        if (loop[0] == 'f') full_omp(c, a, done); else tri_omp(c, a, done);
                        double mx = 0, sum = 0;
                        for (double d : done) { mx = std::max(mx, d); sum += d; }
                        imb_sum += sum > 0 ? mx / (sum / static_cast<double>(t)) : 1.0;
                    }
                    const double sec = std::chrono::duration<double>(clk::now() - t0).count();
                    const double err = max_rel_diff(a, ref);
                    const bool ok = err <= tol;
                    if (!ok) failures++;
                    if (csv) std::printf("%s,%s,%d,%ld,%d,%d,%.6f,%.3f,%.3e,%s\n", loop, sc.name, t, n, evals, r, sec, imb_sum / evals, err, ok ? "yes" : "no");
                    else std::printf("%-4s %-9s threads %d  run %d  %.4f s  imbalance %.2f  rel. error %.1e %s\n", loop, sc.name, t, r, sec,
                                     imb_sum / evals, err, ok ? "OK" : "WRONG");
                }
            }
    if (!csv) std::printf("sequential best %.4f s; %d wrong results\n", seq_best, failures);
    return failures ? 1 : 0;
}
