// PID 1 for the optional diskless QEMU test. Runs only inside the guest.
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

static void stop(const char *message) {
    puts(message);
    fflush(stdout);
    reboot(RB_POWER_OFF);
    _exit(1);
}

int main(void) {
    if (getpid() != 1) return 2;
    if (mount("devtmpfs", "/dev", "devtmpfs", 0, NULL) ||
        mount("proc", "/proc", "proc", 0, NULL) ||
        mount("sysfs", "/sys", "sysfs", 0, NULL)) stop("Guest mount failed");
    int console = open("/dev/console", O_RDWR);
    if (console < 0) return 3;
    for (int i = 0; i < 3; ++i) dup2(console, i);
    char path[64];
    for (int i = 0; i < 64; ++i) {
        snprintf(path, sizeof(path), "/modules/%d.ko", i);
        int fd = open(path, O_RDONLY | O_CLOEXEC);
        if (fd < 0) break;
        if (syscall(SYS_finit_module, fd, "", 0)) {
            perror(path);
            stop("Guest module failed");
        }
        close(fd);
    }
    const char *node = "/dev/dri/renderD128";
    for (int n = 0; n < 50 && access(node, F_OK); ++n) usleep(100000);
    if (chown(node, 1000, 1000) || chmod(node, 0600)) stop("No guest render node");
    pid_t child = fork();
    if (!child) {
        if (setgid(1000) || setuid(1000)) _exit(2);
        setenv("HOME", "/tmp", 1);
        execl("/graphics", "graphics", "egl", node, NULL);
        _exit(3);
    }
    int status;
    if (child <= 0 || waitpid(child, &status, 0) != child || status) stop("Guest rendering failed");
    stop("VM_RENDER_PASS");
}
