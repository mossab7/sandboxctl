#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>

#define DIR "/run/appsbx-services/"
#define LIMIT 1000
static pid_t children[LIMIT];
static volatile sig_atomic_t stopping;

static volatile sig_atomic_t application;

static void stop(int sig) {
    int saved = errno;
    stopping = sig;
    if (application > 0) kill(application, sig);
    errno = saved;
}

static int request(const char *op, const char *arg) {
    char key[65], buf[8192];
    int file = open(DIR "key", O_RDONLY | O_CLOEXEC);
    if (file < 0 || read(file, key, 64) != 64) return 1;
    close(file);
    key[64] = 0;
    struct sockaddr_un address = {.sun_family = AF_UNIX, .sun_path = DIR "socket"};
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0 || connect(fd, (struct sockaddr *)&address, sizeof address)) return 1;
    if (dprintf(fd, "%s %s%s%s\n", key, op, arg ? " " : "", arg ? arg : "") < 0) return 1;
    FILE *in = fdopen(fd, "r");
    if (!in) return 1;
    int result = 1;
    while (fgets(buf, sizeof buf, in)) {
        if (!strcmp(op, "register")) {
            result = strcmp(buf, "ok\n") != 0;
            break;
        }
        fputs(buf, stdout);
        fflush(stdout);
        if (strchr(buf, '\n') && strcmp(op, "subscribe")) {
            result = 0;
            break;
        }
    }
    fclose(in);
    return result;
}

/* Never retain a launcher pipe or a high-numbered descriptor in a sleeper.
   close_range is available on Linux 5.9+, including with older libc headers
   when the syscall number is provided. */
static void close_all(long limit) {
#ifdef SYS_close_range
    if (syscall(SYS_close_range, 0U, ~0U, 0U) == 0) return;
#endif
    if (limit < 0) _exit(125);
    for (long fd = 0; fd < limit; ++fd) close((int)fd);
}

static int supervise(char **command) {
    FILE *tasks = fopen(DIR "tasks", "re");
    int syncfd[2], count = 0, status = 0, result = 125;
    char name[17];
    if (!tasks || pipe2(syncfd, O_CLOEXEC)) return 125;
    struct sigaction action = {.sa_handler = stop};
    sigaction(SIGTERM, &action, NULL);
    sigaction(SIGINT, &action, NULL);
    pid_t supervisor = getpid();
    long limit = sysconf(_SC_OPEN_MAX);
    while (!stopping && fgets(name, sizeof name, tasks)) {
        char *end = strchr(name, '\n');
        if (!end || end == name || count >= LIMIT) goto cleanup;
        *end = 0;
        pid_t child = fork();
        if (child < 0) { perror("placeholder fork"); goto cleanup; }
        if (!child) {
            signal(SIGTERM, SIG_DFL);
            signal(SIGINT, SIG_DFL);
            if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != supervisor ||
                prctl(PR_SET_NAME, name) || write(syncfd[1], ".", 1) != 1) _exit(125);
            close_all(limit);
            for (;;) pause();
        }
        children[count++] = child;
    }
    close(syncfd[1]);
    for (int i = 0; i < count; i++)
        if (read(syncfd[0], name, 1) != 1) goto cleanup;
    close(syncfd[0]);
    if (ferror(tasks) || stopping || request("register", NULL)) {
        fprintf(stderr, "AppSBX: service registration failed\n");
        goto cleanup;
    }
    fclose(tasks);
    if (stopping) goto cleanup;
    pid_t payload = fork();
    if (payload < 0) goto cleanup;
    if (!payload) {
        signal(SIGTERM, SIG_DFL);
        signal(SIGINT, SIG_DFL);
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != supervisor) _exit(125);
        execvp(command[0], command);
        perror("AppSBX payload");
        _exit(127);
    }
    application = payload;
    if (stopping) kill(payload, stopping);
    for (;;) {
        pid_t reaped = waitpid(-1, &status, 0);
        if (reaped < 0 && errno == EINTR) continue;
        if (reaped < 0) break;
        if (reaped == payload) {
            application = 0;
            result = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
            break;
        }
        for (int i = 0; i < count; i++)
            if (children[i] == reaped) children[i] = 0;
    }
cleanup:
    for (int i = 0; i < count; i++)
        if (children[i]) kill(children[i], SIGKILL);
    while (waitpid(-1, NULL, 0) > 0 || errno == EINTR) {}
    return result;
}

int main(int argc, char **argv) {
    if (argc >= 3 && !strcmp(argv[1], "start")) return supervise(argv + 2);
    if (argc == 2 && (!strcmp(argv[1], "list") || !strcmp(argv[1], "subscribe")))
        return request(argv[1], NULL);
    if (argc == 3 && !strcmp(argv[1], "stats") && *argv[2] && strlen(argv[2]) <= 3 &&
        strspn(argv[2], "0123456789") == strlen(argv[2]))
        return request("stats", argv[2]);
    fprintf(stderr, "usage: services list | stats ID | subscribe\n");
    return 2;
}
