#define _GNU_SOURCE
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#define RAM ((size_t)32 << 20)
#define PAGE ((size_t)4096)

/* Exported by the vendored Blood interpreter. */
extern uint32_t step_until(void *board, uint8_t *ram, size_t len, uint64_t deadline);
extern uint32_t rx(void *board, uint32_t byte);
extern void boot(void *board, uint32_t entry);
extern uint32_t load_kernel(uint8_t *ram, size_t len, const uint8_t *image, size_t image_len,
                            const uint8_t *record, size_t record_len);

/* Nanoseconds since boot. Unlike CLOCK_MONOTONIC it counts time asleep, when leases also run out. */
uint64_t guest_uptime(void) {
    struct timespec t;
    clock_gettime(CLOCK_BOOTTIME, &t);
    return (uint64_t)t.tv_sec * 1000000000u + (uint64_t)t.tv_nsec;
}

static uint8_t *at(uint64_t ram) { return (uint8_t *)(uintptr_t)ram; }

/* fd < 0 maps empty RAM. Otherwise pages are shared with the file until written. */
uint64_t guest_map(int32_t fd) {
    int flags = MAP_PRIVATE | MAP_NORESERVE | (fd < 0 ? MAP_ANONYMOUS : 0);
    void *p = mmap(NULL, RAM, PROT_READ | PROT_WRITE, flags, fd, 0);
    return p == MAP_FAILED ? 0 : (uint64_t)(uintptr_t)p;
}

void guest_unmap(uint64_t ram) { munmap(at(ram), RAM); }

uint32_t guest_boot(uint64_t ram, void *board, const uint8_t *image, size_t image_len,
                    const uint8_t *record, size_t record_len) {
    uint32_t entry = load_kernel(at(ram), RAM, image, image_len, record, record_len);
    if (entry >= 0x40000000u) boot(board, entry);
    return entry;
}

uint32_t guest_step(uint64_t ram, void *board, uint64_t deadline) {
    return step_until(board, at(ram), RAM, deadline);
}

uint32_t guest_rx(void *board, uint32_t byte) { return rx(board, byte); }

/* Copies one page out. Returns 0 when the page is all zero. */
uint32_t guest_page(uint64_t ram, uint32_t index, uint8_t *out, size_t out_len) {
    if (index >= RAM / PAGE || out_len != PAGE) return 0;
    const uint8_t *page = at(ram) + index * PAGE;
    memcpy(out, page, PAGE);
    return page[0] != 0 || memcmp(page, page + 1, PAGE - 1) != 0;
}

int32_t guest_file(void) {
    int fd = memfd_create("mitosis-checkpoint", MFD_CLOEXEC);
    if (fd >= 0 && ftruncate(fd, (off_t)RAM) != 0) {
        close(fd);
        return -1;
    }
    return fd;
}

/* Returns 1 when the whole page was stored. */
uint32_t guest_put_page(int32_t fd, uint32_t index, const uint8_t *page, size_t len) {
    if (index >= RAM / PAGE || len != PAGE) return 0;
    return pwrite(fd, page, PAGE, (off_t)(index * PAGE)) == (ssize_t)PAGE;
}

void guest_close(int32_t fd) { close(fd); }

/* Fills one page of a new machine. Returns 1 when the page was in range. */
uint32_t guest_load_page(uint64_t ram, uint32_t index, const uint8_t *page, size_t len) {
    if (index >= RAM / PAGE || len != PAGE) return 0;
    memcpy(at(ram) + index * PAGE, page, PAGE);
    return 1;
}

void guest_load_board(void *board, const uint8_t *bytes, size_t len) { memcpy(board, bytes, len); }

void guest_board(const void *board, uint8_t *out, size_t len) { memcpy(out, board, len); }
