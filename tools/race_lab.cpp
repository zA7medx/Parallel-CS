// Assignment 2 race laboratory: two more shared resources of the N-body force step that can race.
// Race 1 (the potential-energy total 'pot') is in src/nbody.cpp and is run with nbody-omp --variant unsafe.
//
//   Race 2  Newton's third law. Each pair (i, j) with j > i is computed once and the force is added to
//           BOTH bodies, so the thread that owns i also writes ax[j], ay[j], az[j], which another thread may
//           be writing at the same time. Fixes: atomic, critical, private copies per thread (array reduction).
//   Race 3  Close-encounter counter. An integer counts the pairs closer than r_close (used to choose the
//           softening length). count++ from many threads loses increments. Fixes: atomic, critical, reduction.
//
// Build (same flags as the project):  g++ -std=c++17 -O2 -fno-math-errno -fopenmp tools/race_lab.cpp src/nbody.cpp -o build/race-lab
// Run:    build/race-lab --n 2000 --reps 5 --threads 1,2,4,8 --csv > race_lab.csv
// The unsafe versions are for demonstration only: a data race is undefined behaviour in C++.
#include <omp.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <string>
#include <vector>

#include "../src/nbody.hpp"

namespace {

using Acc = std::vector<double>;  // ax | ay | az, 3n values
struct Ctx { const nb::System* s; double G, eps2, rc2; long n; };

// ---------------- Race 2: accelerations with Newton's third law ----------------

// Reference: the project's own loop (every i sums over all j, writes only its own body: no race).
void acc_full_seq(const Ctx& c, Acc& a) {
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

// Same loop, parallel over i. Each thread writes only a[i] of its own i: race free (what the project uses).
void acc_full_omp(const Ctx& c, Acc& a) {
    const auto& s = *c.s; const long n = c.n;
#pragma omp parallel for schedule(static)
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

// The pair term of the third-law loop: force on i from j is +f*m_j*d, force on j from i is -f*m_i*d.
#define PAIR_TERM                                                                              \
    const double dx = s.x[j] - s.x[i], dy = s.y[j] - s.y[i], dz = s.z[j] - s.z[i];            \
    const double inv = 1.0 / std::sqrt(dx * dx + dy * dy + dz * dz + c.eps2);                 \
    const double g3 = c.G * inv * inv * inv;                                                   \
    const double fi = g3 * s.m[j], fj = g3 * s.m[i];

void acc_n3_seq(const Ctx& c, Acc& a) {
    const auto& s = *c.s; const long n = c.n;
    std::fill(a.begin(), a.end(), 0.0);
    for (long i = 0; i < n; ++i)
        for (long j = i + 1; j < n; ++j) {
            PAIR_TERM
            a[i] += fi * dx; a[n + i] += fi * dy; a[2 * n + i] += fi * dz;
            a[j] -= fj * dx; a[n + j] -= fj * dy; a[2 * n + j] -= fj * dz;
        }
}

// RACE: a[j] (and a[i], which is some other thread's j) is written by several threads with no protection.
void acc_n3_unsafe(const Ctx& c, Acc& a) {
    const auto& s = *c.s; const long n = c.n;
    std::fill(a.begin(), a.end(), 0.0);
    double* A = a.data();
#pragma omp parallel for schedule(dynamic, 16)
    for (long i = 0; i < n; ++i)
        for (long j = i + 1; j < n; ++j) {
            PAIR_TERM
            // <-- RACE: another thread may be adding to body i (as its j) at the same time
            A[i] += fi * dx; A[n + i] += fi * dy; A[2 * n + i] += fi * dz;
            // <-- RACE: other threads add to the same body j
            A[j] -= fj * dx; A[n + j] -= fj * dy; A[2 * n + j] -= fj * dz;
        }
}

void acc_n3_atomic(const Ctx& c, Acc& a) {
    const auto& s = *c.s; const long n = c.n;
    std::fill(a.begin(), a.end(), 0.0);
    double* A = a.data();
#pragma omp parallel for schedule(dynamic, 16)
    for (long i = 0; i < n; ++i)
        for (long j = i + 1; j < n; ++j) {
            PAIR_TERM
#pragma omp atomic
            A[i] += fi * dx;
#pragma omp atomic
            A[n + i] += fi * dy;
#pragma omp atomic
            A[2 * n + i] += fi * dz;
#pragma omp atomic
            A[j] -= fj * dx;
#pragma omp atomic
            A[n + j] -= fj * dy;
#pragma omp atomic
            A[2 * n + j] -= fj * dz;
        }
}

void acc_n3_critical(const Ctx& c, Acc& a) {
    const auto& s = *c.s; const long n = c.n;
    std::fill(a.begin(), a.end(), 0.0);
    double* A = a.data();
#pragma omp parallel for schedule(dynamic, 16)
    for (long i = 0; i < n; ++i)
        for (long j = i + 1; j < n; ++j) {
            PAIR_TERM
#pragma omp critical(n3_acc)
            {
                A[i] += fi * dx; A[n + i] += fi * dy; A[2 * n + i] += fi * dz;
                A[j] -= fj * dx; A[n + j] -= fj * dy; A[2 * n + j] -= fj * dz;
            }
        }
}

// Each thread adds into its own private copy of the whole array; OpenMP sums the copies at the end.
void acc_n3_reduction(const Ctx& c, Acc& a) {
    const auto& s = *c.s; const long n = c.n;
    std::fill(a.begin(), a.end(), 0.0);
    double* A = a.data();
    const long len = 3 * n;
#pragma omp parallel for schedule(dynamic, 16) reduction(+ : A[:len])
    for (long i = 0; i < n; ++i)
        for (long j = i + 1; j < n; ++j) {
            PAIR_TERM
            A[i] += fi * dx; A[n + i] += fi * dy; A[2 * n + i] += fi * dz;
            A[j] -= fj * dx; A[n + j] -= fj * dy; A[2 * n + j] -= fj * dz;
        }
}

// ---------------- Race 3: close-encounter counter ----------------

#define CLOSE_TEST                                                                  \
    const double dx = s.x[j] - s.x[i], dy = s.y[j] - s.y[i], dz = s.z[j] - s.z[i]; \
    const bool close = dx * dx + dy * dy + dz * dz < c.rc2;

long long cnt_seq(const Ctx& c) {
    const auto& s = *c.s; long long count = 0;
    for (long i = 0; i < c.n; ++i)
        for (long j = i + 1; j < c.n; ++j) { CLOSE_TEST if (close) count++; }
    return count;
}
long long cnt_unsafe(const Ctx& c) {
    const auto& s = *c.s; long long count = 0;
#pragma omp parallel for schedule(dynamic, 16)
    for (long i = 0; i < c.n; ++i)
        for (long j = i + 1; j < c.n; ++j) {
            CLOSE_TEST
            if (close) count++;   // <-- RACE: read, add, write of a shared integer
        }
    return count;
}
long long cnt_atomic(const Ctx& c) {
    const auto& s = *c.s; long long count = 0;
#pragma omp parallel for schedule(dynamic, 16)
    for (long i = 0; i < c.n; ++i)
        for (long j = i + 1; j < c.n; ++j) {
            CLOSE_TEST
            if (close) {
#pragma omp atomic
                count++;
            }
        }
    return count;
}
long long cnt_critical(const Ctx& c) {
    const auto& s = *c.s; long long count = 0;
#pragma omp parallel for schedule(dynamic, 16)
    for (long i = 0; i < c.n; ++i)
        for (long j = i + 1; j < c.n; ++j) {
            CLOSE_TEST
            if (close) {
#pragma omp critical(close_count)
                count++;
            }
        }
    return count;
}
long long cnt_lock(const Ctx& c) {
    const auto& s = *c.s; long long count = 0;
    omp_lock_t lk; omp_init_lock(&lk);
#pragma omp parallel for schedule(dynamic, 16)
    for (long i = 0; i < c.n; ++i)
        for (long j = i + 1; j < c.n; ++j) {
            CLOSE_TEST
            if (close) { omp_set_lock(&lk); count++; omp_unset_lock(&lk); }
        }
    omp_destroy_lock(&lk);
    return count;
}
long long cnt_reduction(const Ctx& c) {
    const auto& s = *c.s; long long count = 0;
#pragma omp parallel for schedule(dynamic, 16) reduction(+ : count)
    for (long i = 0; i < c.n; ++i)
        for (long j = i + 1; j < c.n; ++j) { CLOSE_TEST if (close) count++; }
    return count;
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

}  // namespace

int main(int argc, char** argv) {
    long n = 2000; int reps = 5; double rclose = 0.5; std::uint64_t seed = 12345; bool csv = false;
    std::vector<int> threads = {1, 2, 4, 8};
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--csv") csv = true;
        else if (i + 1 < argc && a == "--n") n = std::atol(argv[++i]);
        else if (i + 1 < argc && a == "--reps") reps = std::atoi(argv[++i]);
        else if (i + 1 < argc && a == "--rclose") rclose = std::atof(argv[++i]);
        else if (i + 1 < argc && a == "--seed") seed = std::strtoull(argv[++i], nullptr, 10);
        else if (i + 1 < argc && a == "--threads") threads = parse_list(argv[++i]);
        else { std::puts("usage: race-lab [--n N] [--reps R] [--threads 1,2,4,8] [--rclose X] [--seed K] [--csv]"); return 2; }
    }
    nb::System s; nb::init_random(s, static_cast<std::size_t>(n), seed);
    const Ctx c{&s, 1.0, 0.05 * 0.05, rclose * rclose, n};
    using clk = std::chrono::steady_clock;
    auto secs = [](clk::time_point a, clk::time_point b) { return std::chrono::duration<double>(b - a).count(); };

    if (csv) std::puts("race,version,threads,n,rep,seconds,result,reference,rel_error,correct");
    auto line = [&](const char* race, const char* ver, int t, int rep, double sec, double res, double ref, double err, bool ok) {
        if (csv) std::printf("%s,%s,%d,%ld,%d,%.6f,%.12e,%.12e,%.3e,%s\n", race, ver, t, n, rep, sec, res, ref, err, ok ? "yes" : "no");
        else std::printf("%-9s %-10s threads %d  run %d  %.4f s  result %.10g  (reference %.10g, rel. error %.2e) %s\n",
                         race, ver, t, rep, sec, res, ref, err, ok ? "OK" : "WRONG");
    };

    // ---- Race 2 ----
    Acc ref(3 * n), a(3 * n);
    acc_full_seq(c, ref);
    const double tol = 1e-9;  // third-law sums add in a different order, so tiny rounding differences are expected
    struct V2 { const char* name; std::function<void(const Ctx&, Acc&)> f; bool par; };
    const std::vector<V2> v2 = {{"full_seq", acc_full_seq, false}, {"n3_seq", acc_n3_seq, false}, {"full_omp", acc_full_omp, true},
                                {"unsafe", acc_n3_unsafe, true}, {"critical", acc_n3_critical, true},
                                {"atomic", acc_n3_atomic, true}, {"reduction", acc_n3_reduction, true}};
    for (const auto& v : v2)
        for (int t : (v.par ? threads : std::vector<int>{1})) {
            omp_set_num_threads(t);
            const int r_here = std::string(v.name) == "critical" && t > 1 ? std::max(1, reps / 2 + 1) : reps;
            for (int r = 1; r <= r_here; ++r) {
                const auto t0 = clk::now(); v.f(c, a); const auto t1 = clk::now();
                const double err = max_rel_diff(a, ref);
                line("newton3", v.name, t, r, secs(t0, t1), a[0], ref[0], err, err <= tol);
            }
        }

    // ---- Race 3 ----
    const long long cref = cnt_seq(c);
    struct V3 { const char* name; std::function<long long(const Ctx&)> f; bool par; };
    const std::vector<V3> v3 = {{"seq", cnt_seq, false}, {"unsafe", cnt_unsafe, true}, {"critical", cnt_critical, true},
                                {"lock", cnt_lock, true}, {"atomic", cnt_atomic, true}, {"reduction", cnt_reduction, true}};
    for (const auto& v : v3)
        for (int t : (v.par ? threads : std::vector<int>{1})) {
            omp_set_num_threads(t);
            for (int r = 1; r <= reps; ++r) {
                const auto t0 = clk::now(); const long long k = v.f(c); const auto t1 = clk::now();
                const double err = std::fabs(double(k - cref)) / double(cref);
                line("counter", v.name, t, r, secs(t0, t1), double(k), double(cref), err, k == cref);
            }
        }
    return 0;
}
