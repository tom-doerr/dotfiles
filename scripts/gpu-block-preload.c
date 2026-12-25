// LD_PRELOAD library for new terminals on a fragmented GB10 (unified memory).
//
// A new GPU context needs one free 2 MiB block. Other programs take a freed block within milliseconds, so blocks
// released before the program starts are gone when the driver asks 0.4-5 s later. This frees them right before the
// driver call: one at a time from gpu-block-reserve until /proc/buddyinfo shows a free one. Repeating the call after
// a failure does not work: the driver then returns 0x57 (object not found).
//
// Build: gcc -O2 -Wall -Wextra -shared -fPIC -o ~/.local/lib/gpu-block-preload.so gpu-block-preload.c
// Log:   journalctl -g gpu-block-preload
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <syslog.h>
#include <time.h>
#include <unistd.h>

enum { ESC_RM_ALLOC = 0x2B, GR_FIRST = 0x902D };
// A CPU keeps up to 2 freed blocks to itself (pagelist high = 1024 pages, vm.percpu_pagelist_high_fraction), so the 3rd shows up;
// 12 = the reserve daemon hopping over 4 CPUs meanwhile. Set by hand; seen so far: 0-7.
enum { TRIES = 12 };
struct alloc48 { uint32_t root, parent, obj, cls; uint64_t parms, rights; uint32_t size, flags, status, pad; };   // NVOS64

static int (*real)(int, unsigned long, ...);
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e3 + t.tv_nsec / 1e6; }

__attribute__((constructor)) static void init(void) {
    real = dlsym(RTLD_NEXT, "ioctl");
    unsetenv("LD_PRELOAD");   // only this process: shells started in the terminal stay clean
}

static int release(int n) {   // -> blocks left in the reserve, -1 = no answer
    struct sockaddr_un a = {.sun_family = AF_UNIX};
    const char *d = getenv("XDG_RUNTIME_DIR");
    if (!d) return -1;
    snprintf(a.sun_path, sizeof a.sun_path, "%s/gpu-block-reserve.sock", d);
    int s = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0), left = -1;
    struct timeval t = {.tv_sec = 2};
    char b[64] = {0};
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &t, sizeof t);
    int len = snprintf(b, sizeof b, "release %d\n", n);
    if (!connect(s, (void *)&a, sizeof a) && send(s, b, len, MSG_NOSIGNAL) == len) {
        memset(b, 0, sizeof b);
        if (recv(s, b, sizeof b - 1, 0) > 0) sscanf(b, "held %d", &left);
    }
    close(s);
    return left;
}

static int big_free(long *dma_pages) {   // -> free blocks of order >= 9 in zone Normal; dma_pages: pages in such blocks of zone DMA
    char b[4096], *p, *e; int sum = -1; FILE *f = fopen("/proc/buddyinfo", "re");
    if (!f) return -1;
    *dma_pages = 0;
    while (fgets(b, sizeof b, f)) {
        int normal = (p = strstr(b, "Normal")) != NULL;
        if (normal) sum = 0, p += 6;
        else if ((p = strstr(b, "DMA "))) p += 3;
        else continue;
        for (int order = 0;; order++, p = e) {
            long v = strtol(p, &e, 10);
            if (e == p) break;
            if (order >= 9) { if (normal) sum += v; else *dma_pages += v << order; }
        }
    }
    fclose(f);
    return sum;
}

int ioctl(int fd, unsigned long req, ...) {
    va_list v; va_start(v, req); void *p = va_arg(v, void *); va_end(v);
    if (!real) real = dlsym(RTLD_NEXT, "ioctl");   // called before our constructor ran
    if (_IOC_TYPE(req) != 'F' || _IOC_NR(req) != ESC_RM_ALLOC || _IOC_SIZE(req) != sizeof(struct alloc48)) return real(fd, req, p);
    struct alloc48 *o = p;
    double t0 = now(); int freed = 0, left = -1, seen = -1;
    if (o->cls == GR_FIRST) {     // first graphics object on a channel: the driver allocates the context's 2 MiB block now
        long dma, dma0;
        seen = big_free(&dma0);
        for (int tries = 0; seen == 0 && tries < TRIES; tries++, dma0 = dma) {
            if ((left = release(1)) < 0) break;   // no answer from the reserve
            freed++;
            if (left == 0) break;                 // reserve empty
            seen = big_free(&dma);
            if (dma > dma0) tries = -1;           // that was a block of zone DMA, which the driver cannot use: start counting again
        }
    }
    double t1 = now();
    int rc = real(fd, req, p), e = errno;
    if (o->cls == GR_FIRST)
        syslog(rc || o->status ? LOG_ERR : LOG_INFO, "gpu-block-preload: freed %d in %.1f ms, big blocks free %d, reserve left %d; driver %.1f ms, rc %d status %#x",
               freed, t1 - t0, seen, left, now() - t1, rc, o->status);
    errno = e;
    return rc;
}
