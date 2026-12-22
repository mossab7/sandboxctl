// Executed once in a fresh user scope. The child never receives a controller fd.
#define _GNU_SOURCE
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static unsigned long long cpu(void) {
    FILE *f = fopen("cpu.stat", "r");
    unsigned long long v;
    if (!f || fscanf(f, "usage_usec %llu", &v) != 1) exit(111);
    fclose(f);
    return v;
}

static double now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) exit(112);
    return t.tv_sec + t.tv_nsec / 1e9;
}

int main(int argc, char **argv) {
    char line[PATH_MAX];
    FILE *f = fopen("/proc/self/cgroup", "r");
    if (argc < 2 || !f || !fgets(line, sizeof(line), f) || strncmp(line,"0::/",4)) return 113;
    fclose(f);
    line[strcspn(line,"\n")] = 0;
    if (!strstr(line, ".scope") || chdir("/sys/fs/cgroup") || chdir(line+4)) return 114;
    unsigned long long before = cpu();
    double start = now();
    printf("METER_START %.9f %llu %s\n", start, before, line+3);
    fflush(stdout);
    pid_t child = fork();
    if (child == 0) {
        if (chdir("/") || unsetenv("XDG_RUNTIME_DIR") || unsetenv("DBUS_SESSION_BUS_ADDRESS")) _exit(115);
        execvp(argv[1], argv + 1);
        _exit(116);
    }
    int status;
    if (child < 0 || waitpid(child, &status, 0) != child) return 117;
    if (!WIFEXITED(status) || WEXITSTATUS(status)) {
        fprintf(stderr, "Measured child exit=%d signal=%d\n",
                WIFEXITED(status) ? WEXITSTATUS(status) : -1, WIFSIGNALED(status) ? WTERMSIG(status) : 0);
        return 117;
    }
    double finish = now();
    unsigned long long after = cpu(), peak;
    f = fopen("memory.peak", "r");
    if (!f || fscanf(f, "%llu", &peak) != 1 || after <= before) return 118;
    fclose(f);
    printf("METER_END %.9f %llu %llu\n", finish, after - before, peak);
    return 0;
}
