/*
 * The KVM calls that `linux/src/kvm.blood` uses to run small x86-64 machines. A machine has one
 * processor, memory from address 0, a serial port, and nothing else. Every other decision, such as
 * what to load, when to stop and what to save, is made in Blood.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <asm/kvm_para.h>
#include <linux/kvm.h>
#include <pthread.h>
#include <signal.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/random.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#define PAGE 4096u
#define MAX_CPUID 128
#define SERIAL 0x3f8
#define SERIAL_STATUS 0x3fd

#ifndef sigev_notify_thread_id
#define sigev_notify_thread_id _sigev_un._tid
#endif

struct vm {
    int fd, cpu;
    uint8_t *mem;
    size_t len;
    struct kvm_run *run;
    struct timespec end; /* when `linux_run` gives up */
    ino_t file;          /* whose pages it started with, or 0 */
    uint64_t *written;   /* one bit for each page that `linux_write` changed */
    int broken;          /* stopped in a way that `linux_load` may not undo */
    pid_t thread;        /* that last ran it */
    struct vm *next;     /* in `idle` */
};

#define MSR_TIME 0x10
#define MSR_MISC_ENABLE 0x1a0

/* Registers a guest kernel sets once and expects to keep. */
static const uint32_t MSRS[] = {
    0x174,      0x175,      0x176,      0xc0000081, 0xc0000082, 0xc0000083, 0xc0000084,
    0xc0000102, MSR_TIME,       0x4b564d00, 0x4b564d01, MSR_MISC_ENABLE,      0x6e0,      0x277,      0x3b,
};
#define MSR_COUNT (sizeof MSRS / sizeof *MSRS)

struct state {
    struct kvm_regs regs;
    struct kvm_sregs sregs;
    struct kvm_xsave xsave;
    struct kvm_xcrs xcrs;
    struct kvm_lapic_state lapic;
    struct kvm_mp_state mp;
    struct kvm_vcpu_events events;
    struct kvm_irqchip irqchip[3];
    struct kvm_pit_state2 pit;
    struct kvm_clock_data clock;
    struct {
        struct kvm_msrs head;
        struct kvm_msr_entry entries[MSR_COUNT];
    } msrs;
};

static int kvm = -1, run_len;
static struct {
    struct kvm_cpuid2 head;
    struct kvm_cpuid_entry2 entries[MAX_CPUID];
} cpuid;

static _Thread_local struct kvm_run *volatile running;
static _Thread_local timer_t timer;
static _Thread_local int has_timer;

static void on_deadline(int sig) {
    (void)sig;
    struct kvm_run *run = running;
    if (run) run->immediate_exit = 1;
}

/*
 * Tells the guest that it runs on KVM, so that it takes the time and its processor's speed from KVM.
 * Without this it measures them against the old timer chip while it boots, and sometimes never ends.
 */
static void offer_clock(void) {
    for (uint32_t i = 0; i < cpuid.head.nent; i++) {
        struct kvm_cpuid_entry2 *e = &cpuid.entries[i];
        if (e->function == 1) e->ecx |= 1u << 31;
        /* Other KVM features keep state that a checkpoint does not save. */
        if (e->function == KVM_CPUID_FEATURES)
            e->eax &= 1u << KVM_FEATURE_CLOCKSOURCE | 1u << KVM_FEATURE_CLOCKSOURCE2 |
                      1u << KVM_FEATURE_CLOCKSOURCE_STABLE_BIT;
    }
}

/* Opens KVM once, before any other call. Returns 0, or an errno. */
int32_t linux_open(void) {
    if (kvm >= 0) return 0;
    int fd = open("/dev/kvm", O_RDWR | O_CLOEXEC);
    if (fd < 0) return errno;
    cpuid.head.nent = MAX_CPUID;
    run_len = ioctl(fd, KVM_GET_VCPU_MMAP_SIZE, 0);
    if (ioctl(fd, KVM_GET_API_VERSION, 0) != KVM_API_VERSION || run_len <= 0 ||
        ioctl(fd, KVM_GET_SUPPORTED_CPUID, &cpuid) < 0) {
        close(fd);
        return ENOTSUP;
    }
    offer_clock();
    struct sigaction act = {.sa_handler = on_deadline};
    if (sigaction(SIGRTMIN + 3, &act, NULL) != 0) {
        close(fd);
        return errno;
    }
    /* Each machine holds two file handles. */
    struct rlimit files;
    if (getrlimit(RLIMIT_NOFILE, &files) == 0) {
        files.rlim_cur = files.rlim_max;
        setrlimit(RLIMIT_NOFILE, &files);
    }
    kvm = fd;
    return 0;
}

/*
 * Stopped machines that wait to start again from the same file. Putting back the few pages that one
 * changed is far quicker than building a machine and letting it fault in and copy every page again.
 */
static pthread_mutex_t idle_lock = PTHREAD_MUTEX_INITIALIZER;
static struct vm *idle;
static int idle_count;

static struct vm *at(uint64_t h) { return (struct vm *)(uintptr_t)h; }

static void destroy(struct vm *v) {
    if (v->run) munmap(v->run, (size_t)run_len);
    if (v->cpu >= 0) close(v->cpu);
    if (v->fd >= 0) close(v->fd);
    if (v->mem) munmap(v->mem, v->len);
    free(v->written);
    free(v);
}

static size_t log_len(const struct vm *v) { return (v->len / PAGE + 63) / 64 * 8; }

/* Gives a stopped machine the memory it started with again. */
static int rewind_memory(struct vm *v, int32_t file) {
    uint64_t *changed = malloc(log_len(v));
    if (!changed) return 0;
    struct kvm_dirty_log log = {.dirty_bitmap = changed};
    int ok = ioctl(v->fd, KVM_GET_DIRTY_LOG, &log) == 0;
    for (size_t i = 0; ok && i < log_len(v) / 8; i++)
        for (uint64_t bits = changed[i] | v->written[i]; ok && bits; bits &= bits - 1) {
            size_t a = (i * 64 + (size_t)__builtin_ctzll(bits)) * PAGE;
            ok = pread(file, v->mem + a, PAGE, (off_t)a) == PAGE;
        }
    memset(v->written, 0, log_len(v));
    free(changed);
    return ok;
}

/* KVM finishes a port access only when the processor is entered again. */
static int finish_access(struct vm *v) {
    v->run->immediate_exit = 1;
    int entered = ioctl(v->cpu, KVM_RUN, 0);
    v->run->immediate_exit = 0;
    return entered != 0 && errno == EINTR;
}

/* Takes an idle machine that started from `file`, preferably one this thread ran: KVM is slow to change it. */
static struct vm *reuse(ino_t file) {
    pid_t me = (pid_t)syscall(SYS_gettid);
    pthread_mutex_lock(&idle_lock);
    struct vm **found = NULL;
    for (struct vm **p = &idle; *p; p = &(*p)->next)
        if ((*p)->file == file && (!found || (*p)->thread == me)) found = p;
    struct vm *v = found ? *found : NULL;
    if (v) {
        *found = v->next;
        idle_count--;
    }
    pthread_mutex_unlock(&idle_lock);
    return v;
}

/* Keeps the machine for `reuse`, in place of the one that has waited longest if there are too many. */
void linux_free(uint64_t h) {
    struct vm *v = at(h), *old = v;
    if (v->file && !v->broken) {
        pthread_mutex_lock(&idle_lock);
        v->next = idle;
        idle = v;
        old = NULL;
        if (++idle_count > sysconf(_SC_NPROCESSORS_ONLN)) {
            struct vm **p = &idle;
            while ((*p)->next) p = &(*p)->next;
            old = *p;
            *p = NULL;
            idle_count--;
        }
        pthread_mutex_unlock(&idle_lock);
    }
    if (old) destroy(old);
}

/* A machine with empty memory, or with `file`'s pages, which it copies as it writes. 0 on failure. */
uint64_t linux_new(uint64_t len, int32_t file) {
    struct stat info = {0};
    if (file >= 0 && fstat(file, &info) != 0) return 0;
    struct vm *v = file < 0 ? NULL : reuse(info.st_ino);
    if (v) {
        if (finish_access(v) && rewind_memory(v, file)) return (uint64_t)(uintptr_t)v;
        destroy(v);
    }
    v = calloc(1, sizeof *v);
    if (!v) return 0;
    v->file = info.st_ino;
    v->cpu = v->fd = -1;
    v->len = len;
    int flags = MAP_PRIVATE | MAP_NORESERVE | (file < 0 ? MAP_ANONYMOUS : 0);
    void *mem = mmap(NULL, len, PROT_READ | PROT_WRITE, flags, file, 0);
    if (mem == MAP_FAILED) goto fail;
    v->mem = mem;
    v->written = calloc(1, log_len(v));
    if (!v->written) goto fail;
    v->fd = ioctl(kvm, KVM_CREATE_VM, 0);
    if (v->fd < 0) goto fail;
    uint64_t identity = 0xfffbc000ul;
    struct kvm_pit_config pit = {0};
    struct kvm_userspace_memory_region region = {
        .flags = file < 0 ? 0 : KVM_MEM_LOG_DIRTY_PAGES, .memory_size = len, .userspace_addr = (uint64_t)(uintptr_t)mem};
    if (ioctl(v->fd, KVM_SET_TSS_ADDR, 0xfffbd000ul) < 0 ||
        ioctl(v->fd, KVM_SET_IDENTITY_MAP_ADDR, &identity) < 0 ||
        ioctl(v->fd, KVM_CREATE_IRQCHIP, 0) < 0 || ioctl(v->fd, KVM_CREATE_PIT2, &pit) < 0 ||
        ioctl(v->fd, KVM_SET_USER_MEMORY_REGION, &region) < 0)
        goto fail;
    v->cpu = ioctl(v->fd, KVM_CREATE_VCPU, 0);
    if (v->cpu < 0 || ioctl(v->cpu, KVM_SET_CPUID2, &cpuid) < 0) goto fail;
    void *run = mmap(NULL, (size_t)run_len, PROT_READ | PROT_WRITE, MAP_SHARED, v->cpu, 0);
    if (run == MAP_FAILED) goto fail;
    v->run = run;
    return (uint64_t)(uintptr_t)v;
fail:
    destroy(v);
    return 0;
}

static int inside(const struct vm *v, uint64_t addr, size_t len) {
    return addr <= v->len && len <= v->len - addr;
}

uint32_t linux_read(uint64_t h, uint64_t addr, uint8_t *out, size_t len) {
    if (!inside(at(h), addr, len)) return 0;
    memcpy(out, at(h)->mem + addr, len);
    return 1;
}

uint32_t linux_write(uint64_t h, uint64_t addr, const uint8_t *bytes, size_t len) {
    if (!inside(at(h), addr, len)) return 0;
    struct vm *v = at(h);
    memcpy(v->mem + addr, bytes, len);
    for (uint64_t p = addr / PAGE; len && p <= (addr + len - 1) / PAGE; p++) v->written[p / 64] |= 1ull << p % 64;
    return 1;
}

/* Starts in 64-bit mode with page tables at `cr3`, segments 0x10 and 0x18 in the table at `gdt`. */
uint32_t linux_start(uint64_t h, uint64_t entry, uint64_t info, uint64_t stack, uint64_t cr3, uint64_t gdt) {
    struct vm *v = at(h);
    struct kvm_sregs s;
    if (ioctl(v->cpu, KVM_GET_SREGS, &s) < 0) return 0;
    struct kvm_segment code = {.limit = 0xffffffff, .selector = 0x10, .type = 11, .present = 1, .s = 1, .l = 1, .g = 1};
    struct kvm_segment data = {.limit = 0xffffffff, .selector = 0x18, .type = 3, .present = 1, .s = 1, .db = 1, .g = 1};
    s.cs = code;
    s.ds = s.es = s.fs = s.gs = s.ss = data;
    s.gdt.base = gdt;
    s.gdt.limit = 31;
    s.cr3 = cr3;
    s.cr4 |= 0x20;        /* physical address extension */
    s.cr0 |= 0x80000001u; /* paging, protection */
    s.efer |= 0x500;      /* long mode */
    struct kvm_regs r = {.rip = entry, .rsi = info, .rsp = stack, .rflags = 2};
    /*
     * Firmware turns fast string copies on. When they are off, Linux ignores one of the two processor
     * features for them, and on processors with both its memmove then overwrites memory.
     */
    struct {
        struct kvm_msrs head;
        struct kvm_msr_entry misc;
    } m = {.head.nmsrs = 1, .misc.index = MSR_MISC_ENABLE};
    if (ioctl(v->cpu, KVM_GET_MSRS, &m) != 1) return 0;
    m.misc.data |= 1;
    return ioctl(v->cpu, KVM_SET_MSRS, &m) == 1 && ioctl(v->cpu, KVM_SET_SREGS, &s) == 0 &&
           ioctl(v->cpu, KVM_SET_REGS, &r) == 0;
}

/* Interrupts this thread at `end`, at once if that has passed, or never if it is zero. */
static int arm(struct timespec end) {
    if (!has_timer) {
        struct sigevent ev = {.sigev_notify = SIGEV_THREAD_ID, .sigev_signo = SIGRTMIN + 3};
        ev.sigev_notify_thread_id = (int)syscall(SYS_gettid);
        if (timer_create(CLOCK_MONOTONIC, &ev, &timer) != 0) return 0;
        has_timer = 1;
    }
    struct itimerspec t = {.it_value = end};
    return timer_settime(timer, TIMER_ABSTIME, &t, NULL) == 0;
}

static int passed(struct timespec end) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return now.tv_sec > end.tv_sec || (now.tv_sec == end.tv_sec && now.tv_nsec >= end.tv_nsec);
}

/* Gives the machine `ms` from now, over all runs until the next call. */
void linux_limit(uint64_t h, uint32_t ms) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    t.tv_sec += ms / 1000;
    t.tv_nsec += (long)(ms % 1000) * 1000000;
    if (t.tv_nsec >= 1000000000) {
        t.tv_sec++;
        t.tv_nsec -= 1000000000;
    }
    at(h)->end = t;
}

/*
 * Runs until the machine writes to a port or passes its limit, which it must have. The result's low byte says why it
 * stopped: 1 for a write, with the port in bits 8 to 23 and the value in the upper half, 2 when the
 * machine shut down, 3 when time ran out, 4 when KVM failed.
 */
uint64_t linux_run(uint64_t h) {
    struct vm *v = at(h);
    struct kvm_run *r = v->run;
    uint64_t why = 4;
    if (v->end.tv_sec == 0) return why;
    if (passed(v->end)) return 3; /* a quick write could beat the timer */
    running = r; /* before arming, or a limit that has just passed would be missed */
    if (!arm(v->end)) {
        running = NULL;
        return why;
    }
    for (;;) {
        if (ioctl(v->cpu, KVM_RUN, 0) < 0) {
            if (errno == EINTR && !r->immediate_exit) continue;
            why = errno == EINTR ? 3 : 4;
            break;
        }
        if (r->exit_reason == KVM_EXIT_IO) {
            uint8_t *data = (uint8_t *)r + r->io.data_offset;
            if (r->io.direction == KVM_EXIT_IO_OUT) {
                uint32_t value = 0;
                memcpy(&value, data, r->io.size);
                why = 1 | (uint64_t)r->io.port << 8 | (uint64_t)value << 32;
                break;
            }
            /* The serial port is always ready to send and never receives. Other ports are absent. */
            int serial = r->io.port >= SERIAL && r->io.port < SERIAL + 8;
            memset(data, r->io.port == SERIAL_STATUS ? 0x60 : serial ? 0 : 0xff, (size_t)r->io.size * r->io.count);
        } else if (r->exit_reason == KVM_EXIT_MMIO) {
            if (!r->mmio.is_write) memset(r->mmio.data, 0xff, sizeof r->mmio.data);
        } else {
            why = r->exit_reason == KVM_EXIT_SHUTDOWN || r->exit_reason == KVM_EXIT_HLT ? 2 : 4;
            break;
        }
    }
    running = NULL;
    v->broken = why == 2 || why == 4;
    v->thread = (pid_t)syscall(SYS_gettid);
    r->immediate_exit = 0;
    arm((struct timespec){0});
    return why;
}

uint64_t linux_state_size(void) { return sizeof(struct state); }

uint32_t linux_save(uint64_t h, uint8_t *out, size_t len) {
    struct vm *v = at(h);
    if (len != sizeof(struct state)) return 0;
    if (!finish_access(v)) return 0;
    struct state *s = calloc(1, sizeof *s);
    if (!s) return 0;
    s->msrs.head.nmsrs = MSR_COUNT;
    for (size_t i = 0; i < MSR_COUNT; i++) s->msrs.entries[i].index = MSRS[i];
    int ok = ioctl(v->cpu, KVM_GET_REGS, &s->regs) == 0 && ioctl(v->cpu, KVM_GET_SREGS, &s->sregs) == 0 &&
             ioctl(v->cpu, KVM_GET_XSAVE, &s->xsave) == 0 && ioctl(v->cpu, KVM_GET_XCRS, &s->xcrs) == 0 &&
             ioctl(v->cpu, KVM_GET_LAPIC, &s->lapic) == 0 && ioctl(v->cpu, KVM_GET_MP_STATE, &s->mp) == 0 &&
             ioctl(v->cpu, KVM_GET_VCPU_EVENTS, &s->events) == 0 &&
             ioctl(v->cpu, KVM_GET_MSRS, &s->msrs) == (int)MSR_COUNT &&
             ioctl(v->fd, KVM_GET_PIT2, &s->pit) == 0 && ioctl(v->fd, KVM_GET_CLOCK, &s->clock) == 0;
    for (uint32_t i = 0; ok && i < 3; i++) {
        s->irqchip[i].chip_id = i;
        ok = ioctl(v->fd, KVM_GET_IRQCHIP, &s->irqchip[i]) == 0;
    }
    s->clock.flags = 0; /* the guest's clock continues from here, not from the host's */
    memcpy(out, s, sizeof *s);
    free(s);
    return ok;
}

uint32_t linux_load(uint64_t h, const uint8_t *bytes, size_t len) {
    struct vm *v = at(h);
    if (len != sizeof(struct state)) return 0;
    struct state *s = malloc(sizeof *s);
    if (!s) return 0;
    memcpy(s, bytes, sizeof *s);
    /*
     * KVM ignores a processor time that is within a second of the one it expects, as in a machine that is
     * used again, so set a far one first.
     */
    struct {
        struct kvm_msrs head;
        struct kvm_msr_entry time;
    } far = {.head.nmsrs = 1, .time = {.index = MSR_TIME, .data = 1ull << 62}};
    int ok = ioctl(v->cpu, KVM_SET_MSRS, &far) == 1 && ioctl(v->fd, KVM_SET_PIT2, &s->pit) == 0 &&
             ioctl(v->fd, KVM_SET_CLOCK, &s->clock) == 0;
    for (int i = 0; ok && i < 3; i++) ok = ioctl(v->fd, KVM_SET_IRQCHIP, &s->irqchip[i]) == 0;
    ok = ok && ioctl(v->cpu, KVM_SET_SREGS, &s->sregs) == 0 &&
         (s->xcrs.nr_xcrs == 0 || ioctl(v->cpu, KVM_SET_XCRS, &s->xcrs) == 0) &&
         ioctl(v->cpu, KVM_SET_XSAVE, &s->xsave) == 0 &&
         ioctl(v->cpu, KVM_SET_MSRS, &s->msrs) == (int)MSR_COUNT &&
         ioctl(v->cpu, KVM_SET_LAPIC, &s->lapic) == 0 && ioctl(v->cpu, KVM_SET_VCPU_EVENTS, &s->events) == 0 &&
         ioctl(v->cpu, KVM_SET_MP_STATE, &s->mp) == 0 && ioctl(v->cpu, KVM_SET_REGS, &s->regs) == 0;
    free(s);
    return ok;
}

/* Copies all memory that is not zero into a new file for `linux_new`. Returns it, or -1. */
int32_t linux_freeze(uint64_t h) {
    static const uint8_t zero[PAGE];
    struct vm *v = at(h);
    int fd = memfd_create("mitosis-linux", MFD_CLOEXEC);
    if (fd < 0) return -1;
    int ok = ftruncate(fd, (off_t)v->len) == 0;
    for (size_t a = 0; ok && a < v->len; a += PAGE)
        if (memcmp(v->mem + a, zero, PAGE) != 0) ok = pwrite(fd, v->mem + a, PAGE, (off_t)a) == PAGE;
    if (ok) return fd;
    close(fd);
    return -1;
}

/* Closes a file that no new machine will start from, and the machines that waited for one. */
void linux_close(int32_t fd) {
    struct stat info;
    struct vm *v;
    if (fstat(fd, &info) == 0)
        while ((v = reuse(info.st_ino))) destroy(v);
    close(fd);
}

uint32_t linux_random(uint8_t *out, size_t len) {
    return getrandom(out, len, 0) == (ssize_t)len;
}
